"""对话导出的权限、快照、一致性、长历史和发送中断。"""

import asyncio
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db
import private_download
import session_export
import session_store


class ExportTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "DB_PATH": str(Path(folder) / "test.db"),
            "JWT_SECRET_KEY": secrets.token_urlsafe(32), "PYTHON_DOTENV_DISABLED": "1",
        }))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.owner, self.other = [db.create_user(name, "unused")["id"] for name in ("reader", "second")]
        self.sid = db.create_session(self.owner, '检查 "交接" 📄')['id']
        self.url = f"/api/sessions/{self.sid}/export"
        self.doc = db.create_document_with_chunks(
            self.owner, "内部记录.md", 32, "previous", ["原文中还有未引用的段落"], [[1.]],
        )
        self.add("user", '第一行\n第二行 <a href="file">', document_scope=[
            {"id": self.doc["id"], "filename": "内部记录.md", "focus": {"mode": "chunk", "chunk_index": 17}},
        ])
        self.add("assistant", "回答 🖊", trace={
            "steps": [{"tool": "secret-tool-name", "params": "secret-arguments"}],
            "model": "secret-model", "parent_message_id": 1,
        }, completion_tokens=145, sources=[
            {"type": "doc", "filename": "内部记录.md", "doc_id": self.doc["id"],
             "chunk_index": 17, "content": "引用正文", "sampled": True, "secret": "secret-context"},
            {"type": "web", "url": "https://name:secret-password@docs.example.org:88/a?secret-key=a#secret",
             "title": "文章", "content": "网页摘要"},
        ])
        self.revision = session_store.details(self.owner, self.sid)["revision"]

    def add(self, role, text, **kwargs):
        return db.add_message(self.sid, role, text, user_id=self.owner, **kwargs)

    def request(self, *, user=None, expected=200, url=None, **params):
        headers = {}
        if user != "":
            token = auth.create_access_token(user or self.owner, "reader")
            headers["Authorization"] = "Bearer " + token
        response = self.client.get(url or self.url, params=params, headers=headers)
        self.assertEqual(response.status_code, expected, response.content[:160])
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        if expected == 200:
            fmt = params.get("format", "txt")
            self.assertEqual(response.headers["content-disposition"], f'attachment; filename="conversation.{fmt}"')
            self.assertEqual(int(response.headers["content-length"]), len(response.content))
            expected_type = "text/plain" if fmt == "txt" else "application/json"
            self.assertEqual(response.headers["content-type"].split(";")[0], expected_type)
            self.assertIn("sandbox", response.headers["content-security-policy"])
            for private in ("secret", self.owner, self.sid, self.doc["id"], "未引用的段落",
                            "prompt_tokens", "trace_json", "parent_message_id"):
                self.assertNotIn(private.encode(), response.content)
        else:
            self.assertNotIn("content-disposition", response.headers)
        return response

    def test_private_by_default_and_does_not_change_any_data(self):
        before = db.get_messages(self.sid, user_id=self.owner)
        usage = db.get_user_usage(self.owner)
        state = session_store.details(self.owner, self.sid)
        for fmt in ("txt", "json"):
            response = self.request(format=fmt, revision=self.revision)
            for name in ("内部记录", "引用正文", "网页摘要", "docs.example.org"):
                self.assertNotIn(name, response.text)
        data = response.json()
        self.assertFalse(data["include_sources"])
        self.assertEqual(data["session"]["message_count"], 2)
        self.assertEqual(data["session"]["title"], state["title"])
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["messages"], [
            {k: msg[k] for k in ("role", "content", "created_at")} for msg in before
        ])
        text = self.request().text
        self.assertIn('第一行\n第二行 <a href="file">', text)
        self.assertIn("回答 🖊", text)
        self.assertEqual(db.get_messages(self.sid, user_id=self.owner), before)
        self.assertEqual(db.get_user_usage(self.owner), usage)
        self.assertEqual(session_store.details(self.owner, self.sid), state)

    def test_optional_sources_are_only_snapshots_even_after_document_deletion(self):
        db.delete_document(self.doc["id"], self.owner)
        items = self.request(format="json", include_sources=True).json()["messages"]
        self.assertEqual(items[0]["document_scope"], [{"filename": "内部记录.md", "chunk_index": 17}])
        self.assertEqual(items[1]["sources"], [
            {"type": "doc", "filename": "内部记录.md", "chunk_index": 17, "content": "引用正文", "sampled": True},
            {"type": "web", "title": "文章", "site": "docs.example.org", "content": "网页摘要"},
        ])
        text = self.request(include_sources=True).text
        for expected in ("选用资料 · 内部记录.md · 片段 17", "片段 17 · 抽样", "引用正文", "文章 · docs.example.org", "网页摘要"):
            self.assertIn(expected, text)

    def test_auth_ownership_revision_and_invalid_formats(self):
        self.request(user="", expected=401)
        for mode in ("txt", "json"):
            missing = self.request(user=self.other, url="/api/sessions/missing/export", expected=404).json()
            result = self.request(user=self.other, expected=404, revision=999, format=mode, include_sources=True)
            self.assertEqual(missing, result.json())
        self.request(format="html", expected=422)
        self.request(revision=0, expected=422)
        self.request(include_sources="maybe", expected=422)
        self.add("user", "最新内容")
        self.request(revision=self.revision, expected=409)
        rev = session_store.details(self.owner, self.sid)["revision"]
        self.assertIn("最新内容", self.request(revision=rev).text)
        session_store.update_session(self.owner, self.sid, rev, title="改名")
        self.request(revision=rev, expected=409)
        db.delete_session(self.sid, self.owner)
        self.request(expected=404)

    def test_empty_session_long_history_and_interrupted_messages(self):
        sid = db.create_session(self.owner)["id"]
        self.assertEqual(self.request(url=f"/api/sessions/{sid}/export", format="json").json()["messages"], [])
        for i in range(67):
            self.add("user", f"问题 {i}")
        self.add("assistant", "", trace={"finish_status": "failed", "failure": "secret-failure"})
        self.add("assistant", "只答了一半", trace={"finish_status": "stopped"})
        items = self.request(format="json").json()["messages"]
        self.assertEqual(len(items), 71)
        self.assertEqual([m["content"] for m in items[2:69]], [f"问题 {i}" for i in range(67)])
        self.assertEqual([m["finish_status"] for m in items[-2:]], ["failed", "stopped"])
        txt = self.request().text
        self.assertIn("助手（已停止）", txt)
        self.assertIn("助手（生成失败）", txt)

    def test_concurrent_updates_do_not_mix_snapshots(self):
        original = session_export._message
        count = 0

        def change_after_first(msg, include_sources):
            nonlocal count
            count += 1
            if count == 1:
                self.add("user", "下一版才应出现")
            return original(msg, include_sources)

        with patch.object(session_export, "_message", side_effect=change_after_first):
            first = self.request(format="json", revision=self.revision).json()
        self.assertEqual(first["session"]["message_count"], len(first["messages"]))
        self.assertEqual(count, 2)
        self.assertEqual(first["messages"][1]["content"], "回答 🖊")
        self.request(revision=self.revision, expected=409)
        self.assertEqual(self.request(format="json").json()["messages"][-1]["content"], "下一版才应出现")

    def test_bad_old_json_and_nested_untrusted_fields_are_ignored(self):
        self.add("assistant", "有正文", trace={"finish_status": []}, sources=[
            "bad", {"type": "internal", "content": "secret-raw"},
            {"type": "web", "url": "https://[", "title": "无网址", "content": None},
            {"type": "doc", "filename": {"a": "secret"}, "chunk_index": True},
        ])
        with db.get_conn() as conn:
            conn.execute("""UPDATE messages SET trace_json='[', scope_json='{}', sources_json='null'
                         WHERE session_id IN (SELECT id FROM sessions WHERE user_id=? AND id=?) AND role='user'""",
                         (self.owner, self.sid))
        messages = self.request(format="json", include_sources=True).json()["messages"]
        self.assertEqual(messages[0]["document_scope"], [])
        self.assertNotIn("finish_status", messages[-1])
        self.assertEqual(messages[-1]["sources"], [
            {"type": "web", "title": "无网址", "content": ""},
            {"type": "doc", "filename": "", "content": ""},
        ])

    def test_large_export_closes_after_disconnect_and_frees_database_before_send(self):
        self.add("assistant", "很长" * 30000)
        with patch.object(private_download, "SPOOL_LIMIT", 256):
            response = session_export.prepare(self.owner, self.sid, revision=None, fmt="json")
        self.add("user", "生成后新增")
        with db.get_conn() as conn:
            self.assertEqual(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
        self.assertTrue(response._file._rolled)
        frames = []

        async def send(frame):
            frames.append(frame)
            if frame["type"] == "http.response.body":
                raise OSError("client departed")

        with self.assertRaises(ClientDisconnect):
            asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, send))
        self.assertTrue(response._file.closed)
        self.assertEqual(len(frames[1]["body"]), private_download.CHUNK_SIZE)
        self.assertTrue(frames[1]["more_body"])
        self.assertEqual(self.request(format="json").json()["messages"][-1]["content"], "生成后新增")

    def test_tempfile_errors_do_not_expose_partial_files_or_sensitive_paths(self):
        with patch.object(session_export, "_txt", side_effect=OSError("/private/secret-path")):
            response = self.request(expected=503)
        self.assertNotIn("secret", response.text)
