"""断网容器启动和重启后的文档预检、分页筛选与 PDF 物理页号。"""

import hashlib
from http.client import HTTPConnection

from pdf_fixture import pdf
from word_fixture import docx, paragraph, table


def verify_alias(api, user, doc_id, other=None):
    raw = "evidence".encode("utf-16")
    path = "/api/documents/preflight"
    digest = {"kind": "utf16", "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    if other:
        assert api(path, digest, token=user)["status"] == "missing"
        same = api("/api/documents", raw, token=user, upload=True)
        assert same["reused"] and same["id"] == doc_id
        assert api(path, digest, token=other)["status"] == "missing"
    assert api(path, digest, token=user)["document"]["id"] == doc_id


def verify_pdf(api, user, *, other=None, pdf_id=None):
    base = "/api/documents"
    if other:
        raw = pdf("first", "", "third")
        doc = api(base + "/keyword", raw, token=user, upload=True, filename="manual.pdf")
        assert doc["index_mode"] == "keyword" and not doc["reused"]
        pdf_id = doc["id"]

    path = base + "/" + pdf_id
    result = api(path + "/chunks", token=user)
    assert result["document"]["pdf_page_count"] == 3
    assert result["chunks"][0]["pdf_pages"] == [1, 3]
    assert api(path + "/pdf-pages/2", token=user) == {
        "page_count": 3, "page": 2, "first_chunk": None, "last_chunk": None,
    }
    assert api(path + "/pdf-pages/3", token=user)["first_chunk"] == 1
    first = api(base + "?limit=1", token=user)
    assert first["total"] == 3 and len(first["documents"]) == 1
    second = api(base + "/page", {"cursor": first["next_cursor"]}, token=user)
    docs = first["documents"] + second["documents"]
    assert len({row["id"] for row in docs}) == 3 and not second["next_cursor"]
    filters = {"file_type": "pdf", "index_mode": "keyword", "query": "THIRD", "search_in": "content"}
    hits = api(base + "/page", filters, token=user)["documents"]
    assert len(hits) == 1 and hits[0]["id"] == pdf_id and hits[0]["pdf_pages"] == [1, 3]
    ids = {"document_ids": [pdf_id]}
    assert api(base + "/resolve", ids, token=user)["documents"][0]["filename"] == "manual.pdf"
    if other:
        api(path + "/pdf-pages/2", token=other, expected=404)
        assert api(base + "/page", filters, token=other)["documents"] == []
        assert api(base + "/resolve", ids, token=other)["documents"] == []
        print("PASS paged catalog, PDF references, blank page and owner-only page lookup")
        return pdf_id
    api(path, token=user, method="DELETE")
    api(path + "/pdf-pages/1", token=user, expected=404)
    print("PASS retained PDF page numbers and catalog filters after restart, removed with document")


def verify_bookmark_export(api, user, doc_id, other=None):
    assert api("/api/health")["bookmark_export"]
    route = "/api/bookmarks/export"
    filters = {"only_notes": True, "document_ids": [doc_id], "query": "核对的备注"}
    info = api(route + "/preview", filters, token=user)
    assert info["total"] == info["note_count"] == info["document_count"] == 1
    body = dict(filters, format="json", plan_id=info["plan_id"], confirmed=True)
    if other:
        api(route + "/preview", filters, token=other, expected=404)
        api(route, body, token=other, expected=404)
        api(route, dict(body, only_notes=False), token=user, expected=409)
    location, = api(route, body, token=user)["bookmarks"]
    assert "note" not in location and "content" not in location and "doc_id" not in location
    assert location["filename"] == "sample.md" and location["document_number"] == location["chunk_index"] == 1
    note, = api(route, dict(body, include_notes=True), token=user)["bookmarks"]
    assert note == dict(location, note="登录后核对的备注")
    print("PASS filtered bookmarks, private opt-in note and owner-only JSON download")
    return info["plan_id"]


def verify_word(api, user, other):
    assert api("/api/health")["docx_import"]
    raw = docx(paragraph("Assembly") + table([["Item", "Batch"], ["Cable", "Q138"]]),
               extra={"word/comments.xml": b"omitted"})
    base = "/api/documents"
    info = api(base + "/import/inspect", raw, upload=True, filename="test.docx", token=user)
    text = "Assembly\n\nItem | Batch\n\nCable | Q138"
    assert info["format"] == "DOCX" and info["samples"][0]["content"] == text
    saved = api(base + "/keyword", raw, upload=True, filename="test.docx", token=user)
    hits = api(base + "/page", {"file_type": "docx", "query": "q138"}, token=user)["documents"]
    assert len(hits) == 1 and hits[0]["id"] == saved["id"]
    path = base + "/keyword/preflight"
    probe = {"kind": "docx", "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}
    assert api(path, probe, token=other)["status"] == "missing"
    assert api(path, probe, token=user)["document"]["id"] == saved["id"]
    again = api(base + "/keyword", text.encode(), upload=True, token=user)
    assert again["reused"] and again["id"] == saved["id"]
    api(base + "/" + saved["id"], method="DELETE", token=user)
    assert api(path, probe, token=user)["status"] == "missing"
    print("PASS DOCX inspection, table text, filtering, private preflight and reuse across file formats")


def verify_upload_limits(api, user):
    path = "/api/documents/import/inspect"
    # 仅发送请求头。服务端无需先读取文件，即可作出登录与请求总长判断。
    for token, status in ((None, 401), (user, 413)):
        conn = HTTPConnection("127.0.0.1", 8000, timeout=5)
        try:
            conn.putrequest("POST", path)
            if token:
                conn.putheader("Authorization", "Bearer " + token)
            conn.putheader("Content-Type", "multipart/form-data; boundary=OfflineTest")
            conn.putheader("Content-Length", str(11 * 1024 * 1024))
            conn.putheader("Expect", "100-continue")
            conn.endheaders()
            with conn.getresponse() as response:
                assert response.status == status and response.getheader("Cache-Control") == "no-store"
        finally:
            conn.close()
    # 真正发送一份恰好 10 MiB 的文件，额外留出的表单空间不影响合法文件。
    content = b"allowed".ljust(10 * 1024 * 1024)
    review = api(path, content, token=user, upload=True)
    assert review["characters"] == 7 and review["samples"][0]["content"] == "allowed"
    assert not api("/api/documents", token=user)["documents"]
    print("PASS early upload login and size check before body, exact 10 MiB file inspected without storage")


def verify_library_chat(api, user, other):
    """当前账号仅有一份关键词文档，另一个账号有同名、正文部分相同的资料。"""
    from offline_provider import OfflineProvider

    assert api("/api/health")["library_chat"]
    path = "/api/chat/library"
    req = {"message": "isolated-library"}
    calls, chats = OfflineProvider.calls, OfflineProvider.chats
    api(path, req, token=user, expected=409)
    saved = api("/api/documents/keyword", b"private-evidence", upload=True, token=user)
    api(path, dict(req, document_ids=[saved["id"]]), token=user, expected=422)
    events = api(path, req, token=user)
    assert events[-1]["trace"]["library_only"] is True
    assert events[-1]["turn_usage"]["total_tokens"] == 36
    assert [hit["doc_id"] for e in events for hit in e.get("sources", [])] == [saved["id"]]
    session_id = events[0]["session"]["id"]
    api(path, dict(req, session_id=session_id), token=other, expected=404)
    history = api(f"/api/sessions/{session_id}/messages?limit=2", token=user)["messages"]
    assert all(m["trace"]["library_only"] is True for m in history)
    assert history[1]["trace"]["parent_message_id"] == history[0]["id"]
    plain = api("/api/chat", {"message": "limit-check", "session_id": session_id}, token=user)
    assert plain[-2]["trace"]["finish_reason"] == "length"
    assert OfflineProvider.calls == calls and OfflineProvider.chats == chats + 3
    print("PASS whole-library SSE, own evidence, no external tools, history isolation and zero embeddings")
