"""仅在隔离的本地验证容器内执行。标准库模拟兼容对话与向量服务，真实调用 SDK。"""

from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if os.environ.get("LOCAL_SMOKE_TEST") != "1" or os.environ.get("DB_PATH") != "/app/data/chat.db":
    raise SystemExit("仅供本地 smoke 容器使用")

from offline_provider import OfflineProvider
from library_checks import verify_alias, verify_bookmark_export, verify_library_chat, verify_pdf, verify_upload_limits, verify_word

BASE = "http://127.0.0.1:8000"
STATE = Path("/app/data/smoke-state.json")


def api(path, data=None, *, token=None, method=None, expected=200, upload=False, background=False, form=None,
        filename="sample.md"):
    headers = {"Prefer": "respond-async"} if background else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None and not upload:
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    if upload:
        headers["Content-Type"] = "multipart/form-data; boundary=OfflineTest"
        fields = b"".join(
            f'--OfflineTest\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
            for key, value in (form or {}).items()
        )
        mime = "application/pdf" if filename.endswith(".pdf") else "text/plain"
        if filename.endswith(".docx"):
            mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        header = (f'--OfflineTest\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                  f'Content-Type: {mime}\r\n\r\n')
        data = fields + header.encode() + data + b"\r\n--OfflineTest--\r\n"
    request = Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=20) as response:
            assert response.status == expected, (path, response.status)
            if path.startswith("/api/"):
                assert response.headers.get("Cache-Control") == "no-store"
                assert response.headers.get("X-Content-Type-Options") == "nosniff"
            body = response.read()
            if path in ("/api/chat", "/api/chat/library"):
                frames = [line[6:] for line in body.splitlines() if line.startswith(b"data: ")]
                assert frames[-1] == b"[DONE]"
                return [json.loads(data) for data in frames[:-1]]
            return json.loads(body) if path.startswith("/api/") else body
    except HTTPError as exc:
        assert exc.code == expected, (path, exc.code, exc.read(160))
        return None


def import_checked(user, other):
    assert api("/api/health")["import_review"]
    base = "/api/documents/import/"
    item = api(base + "inspect", b"evidence", token=user, upload=True)
    plan = item["options"]["hybrid"]
    assert plan["batches"] == 1 and item["samples"][0]["content"] == "evidence"
    fields = {"plan_id": plan["plan_id"], "mode": "hybrid", "confirmed": "true"}
    api(base + "confirm", b"evidence", token=other, expected=409, upload=True, form=fields)
    api(base + "confirm", b"changed", token=user, expected=409, upload=True, form=fields)
    assert OfflineProvider.calls == 0 and api("/api/documents", token=user)["documents"] == []
    doc = api(base + "confirm", b"evidence", token=user, upload=True, form=fields)
    same = api(base + "inspect", b"evidence", token=user, upload=True)["options"]
    assert same["hybrid"]["id"] == doc["id"] and same["keyword"]["status"] == "new"
    return doc


def check_rebuild(user, other):
    """只在本测试隔离进程内模拟旧配置。应用进程一直使用当前版本。"""
    import asyncio
    from unittest.mock import patch
    import rag

    owner = api("/api/auth/me", token=user)["user"]["id"]
    raw = b"revision-migration"
    start = OfflineProvider.calls
    with patch.dict(os.environ, EMBEDDING_REVISION="previous"):
        old = asyncio.run(rag.ingest_document(owner, "revision.txt", raw))
    path = "/api/documents/" + old["id"]
    result = api(path + "/chunks", token=user)
    plan = result["semantic_rebuild"]
    assert not result["document"]["index_compatible"] and plan["previous_model"] == plan["model"]
    confirm = {"confirmed": True, "plan_id": plan["plan_id"]}
    api(path + "/semantic", confirm, token=user, expected=409)
    confirm["replace_existing"] = True
    api(path + "/semantic", confirm, token=other, expected=404)
    assert OfflineProvider.calls == start + 1
    updated = api(path + "/semantic", confirm, token=user)
    assert updated["id"] == old["id"]
    assert api(path + "/chunks", token=user)["document"]["index_compatible"]
    assert api("/api/documents", raw, token=user, upload=True)["id"] == old["id"]
    assert OfflineProvider.calls == start + 2
    api(path, token=user, method="DELETE")


def check_upgrade(user, other):
    payload = b"unrelated " * 1600
    doc = api("/api/documents/keyword", payload, token=user, upload=True)
    assert doc["index_mode"] == "keyword" and OfflineProvider.calls == 1
    path = "/api/documents/" + doc["id"]
    plan = api(path + "/chunks", token=user)["semantic_upgrade"]
    assert plan["batches"] == 2
    confirm = {"confirmed": True, "plan_id": plan["plan_id"]}
    api(path + "/semantic", confirm, token=other, expected=404)
    api(path + "/semantic", dict(confirm, confirmed=False), token=user, expected=400)
    receipt = api(path + "/semantic", confirm, token=user, background=True, expected=202)
    status = "/api/documents/uploads/" + receipt["upload_id"]
    api(status, token=other, expected=404)
    for _ in range(100):
        result = api(status, token=user)
        if result["status"] == "completed":
            break
        time.sleep(.05)
    assert result["document"]["id"] == doc["id"]
    assert result["document"]["index_mode"] == "hybrid" and OfflineProvider.calls == 3
    assert api("/api/documents", payload, token=user, upload=True)["reused"]
    assert OfflineProvider.calls == 3
    return doc["id"]


def check_chat(user, other, doc_id):
    req = {"message": "核对依据", "document_ids": [doc_id]}
    api("/api/chat", req, token=other, expected=404)
    assert OfflineProvider.chats == 0
    events = api("/api/chat", req, token=user)
    assert not any("error" in event for event in events)
    assert OfflineProvider.chats == 2 and OfflineProvider.calls == 4
    assert "".join(event.get("content", "") for event in events) == "找到模拟依据。"
    assert events[-1]["turn_usage"]["total_tokens"] == 36
    assert [hit["doc_id"] for e in events for hit in e.get("sources", [])] == [doc_id]
    session_id = events[0]["session"]["id"]
    path = "/api/sessions/" + session_id
    api(path + "/messages", token=other, expected=404)
    info = api(path, token=user)
    assert info["message_count"] == 2 and not info["pinned"]
    changes = {"revision": info["revision"], "title": "引用核对", "pinned": True}
    api(path, token=other, expected=404)
    api(path, changes, method="PATCH", token=other, expected=404)
    saved = api(path, changes, method="PATCH", token=user)
    assert saved["pinned"] and saved["title"] == changes["title"]
    api(path + "?revision=" + str(info["revision"]), method="DELETE", token=user, expected=409)
    return session_id


def save_group(user, other, doc_id, upgraded):
    initial = OfflineProvider.calls
    data = {"name": "受控范围", "document_ids": [upgraded, doc_id]}
    item = api("/api/document-groups", data, token=user)
    path = "/api/document-groups/" + item["id"]
    assert [doc["id"] for doc in item["documents"]] == data["document_ids"]
    assert api("/api/document-groups", token=other)["groups"] == []
    api(path, token=other, expected=404)
    api(path + "?revision=1", token=other, method="DELETE", expected=404)
    api("/api/document-groups", data, token=other, expected=404)
    query = {"query": "evidence", "document_ids": data["document_ids"]}
    result = api("/api/documents/retrieve", query, token=user)
    assert result["semantic"] == "not_requested" and [h["doc_id"] for h in result["hits"]] == [doc_id]
    api("/api/documents/retrieve", {**query, "use_semantic": True}, token=other, expected=404)
    assert OfflineProvider.calls == initial
    search = api("/api/documents/retrieve", {**query, "use_semantic": True}, token=user)
    assert search["semantic"] == "ready" and search["hits"][0]["doc_id"] == doc_id
    assert OfflineProvider.calls == initial + 1 and OfflineProvider.chats == 3
    return item["id"]


def verify_group(user, group_id, doc_id, upgraded):
    path = "/api/document-groups/" + group_id
    item = api(path + "?revision=1", token=user)
    assert item["name"] == "受控范围" and [d["id"] for d in item["documents"]] == [upgraded, doc_id]
    local = api("/api/documents/retrieve", {"query": "evidence"}, token=user)
    assert local["hits"][0]["matched_terms"] == ["evidence"]
    updated = api(path, {"revision": 1, "name": "更新后的组"}, token=user, method="PATCH")
    assert updated["revision"] == 2
    api(path + "?revision=1", token=user, method="DELETE", expected=409)
    api(path + "?revision=2", token=user, method="DELETE")
    assert api("/api/document-groups", token=user)["groups"] == []
    assert len(api("/api/documents", token=user)["documents"]) == 2
    assert OfflineProvider.calls == OfflineProvider.chats == 0



def check_picked(user, other, doc_id, upgraded):
    body = {"document_ids": [doc_id, upgraded], "document_focus": {"mode": "passages", "passages": [
        {"doc_id": upgraded, "chunk_index": 8}, {"doc_id": doc_id, "chunk_index": 1},
        {"doc_id": upgraded, "chunk_index": 3},
    ]}}
    path = "/api/documents/passages/preview"
    api(path, body, token=other, expected=404)
    info = api(path, body, token=user)
    assert [r["chunk_index"] for r in info["sources"]] == [1, 3, 8]
    assert "备注" not in json.dumps(info, ensure_ascii=False)
    request = {**body, "message": "选段核对"}
    api("/api/chat", request, token=other, expected=404)
    assert OfflineProvider.chats == 4 and OfflineProvider.calls == 8
    events = api("/api/chat", request, token=user)
    assert info["sources"] == events[1]["sources"]
    assert "".join(e.get("content", "") for e in events) == "选段核对完成。"
    assert OfflineProvider.chats == 5 and OfflineProvider.calls == 8
    return events[0]["session"]["id"]


def verify():
    for _ in range(120):
        try:
            if api("/api/health")["status"] == "ok":
                break
        except URLError:
            time.sleep(0.25)
    else:
        raise RuntimeError("health check timed out")
    assert b'id="root"' in api("/")
    assert api("/api/health")["mcp_tools_count"] > 0
    api("/api/documents", expected=401)
    assert not Path("/app/.env").exists() and not Path("/run/secrets/proxy_ca").exists()
    if sys.argv[1] == "init":
        state = {"username": "local_smoke", "password": secrets.token_urlsafe(16)}
        user = api("/api/auth/register", state)["token"]
        other = api("/api/auth/register", {"username": "smoke_other", "password": secrets.token_urlsafe(16)})["token"]
        verify_upload_limits(api, user)
        doc = import_checked(user, other)
        verify_alias(api, user, doc["id"], other)
        assert not doc["reused"] and OfflineProvider.calls == 1
        copy = api("/api/documents", b"evidence", token=user, upload=True)
        assert copy["reused"] and doc["id"] == copy["id"] and OfflineProvider.calls == 1
        chunks = f"/api/documents/{doc['id']}/chunks"
        assert api(chunks, token=user)["chunks"][0]["content"] == "evidence"
        api(chunks, token=other, expected=404)
        api("/api/documents/" + doc["id"], token=other, method="DELETE", expected=404)
        assert api("/api/documents/search?q=evidence", token=other)["documents"] == []
        alternate = api("/api/documents/keyword", b"evidence", token=user, upload=True)
        assert api("/api/documents/duplicates", token=user)["groups"] == [[alternate["id"], doc["id"]]]
        assert api("/api/documents/duplicates", token=other)["groups"] == []
        api("/api/documents/" + alternate["id"], token=user, method="DELETE")
        assert api("/api/documents/duplicates", token=user)["groups"] == []
        upgraded = check_upgrade(user, other)
        pair = {"document_ids": [doc["id"], upgraded]}
        api("/api/documents/compare", pair, token=other, expected=404)
        diff = api("/api/documents/compare", pair, token=user)
        assert diff["counts"]["changed"] == 1 and diff["counts"]["added"] == diff["right"]["chunk_count"] - 1
        assert diff["has_more"] and len(diff["rows"]) == 6 and diff["rows"][0]["left"]["content"] == "evidence"
        assert OfflineProvider.calls == 3 and OfflineProvider.chats == 0
        saved = {"doc_id": doc["id"], "chunk_index": 1, "note": "登录后核对的备注"}
        api("/api/bookmarks", saved, token=other, expected=404)
        mark = api("/api/bookmarks", saved, token=user)
        api("/api/bookmarks", saved, token=user, expected=409)
        api("/api/documents/" + doc["id"], token=user, method="DELETE", expected=409)
        assert api("/api/bookmarks/search", {}, token=other)["bookmarks"] == []
        assert mark["note"] not in json.dumps(api(chunks, token=user), ensure_ascii=False)
        session = check_chat(user, other, doc["id"])
        api(f"/api/sessions/{session}/export?format=json", token=other, expected=404)
        overview = {"message": "请概括", "document_ids": [upgraded], "document_focus": {"mode": "overview"}}
        events = api("/api/chat", overview, token=user)
        assert len(events[1]["sources"]) == 12 and events[1]["sources"][-1]["sampled"]
        assert "".join(e.get("content", "") for e in events) == "概览完成。"
        assert OfflineProvider.chats == 3 and OfflineProvider.calls == 4
        separate = api("/api/documents", b"evidence", token=other, upload=True)
        assert not separate["reused"] and separate["id"] != doc["id"] and OfflineProvider.calls == 5
        assert api("/api/documents", b"evidence", token=other, upload=True)["id"] == separate["id"]
        assert OfflineProvider.calls == 5
        api("/api/documents/" + separate["id"], token=user, expected=404, method="DELETE")
        api("/api/documents/" + separate["id"], token=other, method="DELETE")
        assert api("/api/documents", token=other)["documents"] == []
        assert api(chunks, token=user)["chunks"][0]["content"] == "evidence"
        check_rebuild(user, other)
        state["group"] = save_group(user, other, doc["id"], upgraded)
        hits = api("/api/documents/search", {"query": "evidence"}, token=user)["documents"]
        assert [h["id"] for h in hits] == [doc["id"]]
        assert api(chunks, {"query": "evidence"}, token=user)["total"] == 1
        assert api("/api/sessions/search", {"query": "引用核对"}, token=user)["sessions"][0]["id"] == session
        assert api("/api/sessions/search", {"query": "引用核对"}, token=other)["sessions"] == []
        first = api("/api/sessions?limit=1", token=user)
        assert first["sessions"][0]["id"] == session and first["latest"]["id"] != session
        query = {"cursor": first["next_cursor"], "limit": 1}
        second = api("/api/sessions/page", query, token=user)
        assert second["sessions"][0]["id"] == first["latest"]["id"]
        assert not api("/api/sessions/page", {"query": "引用核对"}, token=other)["sessions"]
        limited = api("/api/chat", {"message": "limit-check"}, token=user)
        assert limited[-2]["trace"]["finish_reason"] == "length" and "长度上限" in limited[-1]["error"]
        assert limited[-2]["turn_usage"]["total_tokens"] == 18
        assert OfflineProvider.chats == 4 and OfflineProvider.calls == 8
        assert api("/api/health")["passage_focus"]
        state["picked"] = check_picked(user, other, doc["id"], upgraded)
        verify_word(api, user, other)
        state["pdf"] = verify_pdf(api, user, other=other)
        state["checked"] = verify_bookmark_export(api, user, doc["id"], other)
        assert OfflineProvider.calls == 8 and OfflineProvider.chats == 5
        verify_library_chat(api, other, user)
        STATE.write_text(json.dumps({**state, "id": doc["id"], "upgraded": upgraded, "session": session}))
        print("PASS image, static assets, MCP, JWT, real SDK embeddings, async upgrade, revision rebuild, UTF-16 reuse, scoped SSE, truncation, overview, ownership, search, exact passages, import review")
    else:
        state = json.loads(STATE.read_text())
        doc_id = state.pop("id")
        upgraded = state.pop("upgraded")
        group_id = state.pop("group")
        session = state.pop("session")
        picked = state.pop("picked")
        pdf_id = state.pop("pdf")
        checked = state.pop("checked")
        user = api("/api/auth/login", state)["token"]
        verify_alias(api, user, doc_id)
        verify_pdf(api, user, pdf_id=pdf_id)
        assert verify_bookmark_export(api, user, doc_id) == checked
        docs = api("/api/documents", token=user)["documents"]
        assert {d["id"] for d in docs} == {doc_id, upgraded}
        assert all(d["index_mode"] == "hybrid" for d in docs)
        info = api(f"/api/sessions/{session}", token=user)
        assert info["title"] == "引用核对" and info["pinned"] and info["message_count"] == 2
        messages = api(f"/api/sessions/{session}/messages?limit=30", token=user)["messages"]
        assert len(messages) == 2 and messages[0]["document_scope"][0]["id"] == doc_id
        assert messages[1]["sources"][0]["doc_id"] == doc_id
        assert messages[1]["trace"]["parent_message_id"] == messages[0]["id"]
        export = f"/api/sessions/{session}/export?format=json&revision={info['revision']}"
        clean = api(export, token=user)["messages"]
        assert len(clean) == 2 and all("trace" not in m and "sources" not in m for m in clean)
        cited = api(export + "&include_sources=true", token=user)["messages"]
        assert cited[1]["sources"][0]["content"] == "evidence"
        assert doc_id not in json.dumps(cited)
        marks = api("/api/bookmarks/search", {"query": "核对的备注", "only_notes": True}, token=user)
        assert marks["total"] == 1 and marks["bookmarks"][0]["doc_id"] == doc_id
        assert marks["bookmarks"][0]["note"] not in json.dumps(cited, ensure_ascii=False)
        assert marks["bookmarks"][0]["content"] == "evidence"
        links = api("/api/documents/" + doc_id + "/references", token=user)
        assert links["total"] == links["questions"] == links["answers"] == 2 and links["group_count"] == 1
        restored = api(f"/api/sessions/{picked}/messages?limit=2", token=user)["messages"]
        assert restored[0]["document_scope"][1]["focus"] == {"mode": "passages", "chunk_indices": [3, 8]}
        assert [s["chunk_index"] for s in restored[1]["sources"]] == [1, 3, 8]
        assert links["bookmark_count"] == links["note_count"] == links["bookmark_revision"] == 1
        verify_group(user, group_id, doc_id, upgraded)
        target = next(r["last_message_id"] for r in links["sessions"] if r["id"] == session)
        located = api(f"/api/sessions/{session}/messages?around_id={target}&limit=1", token=user)
        assert located["messages"] == [messages[1]] and located["target_id"] == target
        copy = api("/api/documents", b"evidence", token=user, upload=True)
        assert copy["reused"] and copy["id"] == doc_id and OfflineProvider.calls == 0
        assert OfflineProvider.chats == 0
        print("PASS persistent documents, aliases, groups, private notes, pinned title, export, citation and trace after restart, zero new model requests")


with ThreadingHTTPServer(("127.0.0.1", 9193), OfflineProvider) as server:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        verify()
    finally:
        server.shutdown()
        thread.join(3)
