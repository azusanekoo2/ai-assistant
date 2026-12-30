"""本人会话标题、置顶和带版本删除。确保变动的会话不会被旧标签页误删。"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db
import session_store


class SessionManagementTests(unittest.TestCase):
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
        self.a, self.b = [db.create_user(name, "unused")["id"] for name in ("aaa", "bbb")]
        self.sid = db.create_session(self.a)["id"]
        self.url = f"/api/sessions/{self.sid}"
        self.doc = db.create_document_with_chunks(self.a, "手册.md", 15, "old", ["保留正文"], [[1.]])
        db.add_message(self.sid, "user", "检查资料", user_id=self.a)
        db.add_message(self.sid, "assistant", "私密结果", user_id=self.a, completion_tokens=30,
                       sources=[{"doc_id": self.doc["id"], "content": "保留快照"}])

    def request(self, method="GET", url=None, *, user=None, expected=200, **kwargs):
        headers = {}
        if user != "":
            headers["Authorization"] = f"Bearer {auth.create_access_token(user or self.a, 'test')}"
        res = self.client.request(method, url or self.url, headers=headers, **kwargs)
        self.assertEqual(res.status_code, expected, res.text)
        if expected == 200:
            self.assertEqual(res.headers["cache-control"], "no-store")
        return res.json()

    def test_metadata_pin_and_edited_title_remain_consistent_across_all_views(self):
        first = self.request()
        self.assertEqual(first["message_count"], 2)
        self.assertIs(first["pinned"], False)
        self.assertNotIn("私密结果", str(first))
        before = db.get_messages(self.sid, user_id=self.a)
        changed = self.request("PATCH", json={"revision": first["revision"], "title": "  新名称  ", "pinned": True})
        self.assertIs(changed["pinned"], True)
        self.assertEqual(changed["updated_at"], first["updated_at"])
        self.assertEqual(changed["revision"], first["revision"] + 1)
        db.init_db()
        for view in (self.request(), self.request(url="/api/sessions")["sessions"][0],
                     self.request(url="/api/sessions?q=新名称")["sessions"][0],
                     self.request(url=self.url + "/messages?limit=1")["session"]):
            self.assertEqual(view["title"], "新名称")
            self.assertEqual(view["revision"], changed["revision"])
            self.assertIs(view["pinned"], True)
        self.assertEqual(db.get_messages(self.sid, user_id=self.a), before)
        self.assertEqual(db.get_user_usage(self.a)["total_tokens"], 30)
        unpinned = self.request("PATCH", json={"revision": changed["revision"], "pinned": False})
        self.assertIs(unpinned["pinned"], False)
        self.assertEqual(unpinned["title"], "新名称")
        db.add_message(self.sid, "user", "不能替换已有标题", user_id=self.a)
        self.assertEqual(self.request()["title"], "新名称")

    def test_forbidden_requests_return_no_metadata_or_revision(self):
        before = self.request()
        for method, options in (("GET", {}), ("PATCH", {"json": {"revision": 1, "title": "覆盖"}}),
                                ("DELETE", {"params": {"revision": 1}}), ("DELETE", {})):
            self.request(method, user="", expected=401, **options)
            denied = self.request(method, user=self.b, expected=404, **options)
            absent = self.request(method, "/api/sessions/missing", user=self.b, expected=404, **options)
            self.assertEqual(denied, absent)
        self.assertEqual(self.request(), before)
        self.assertEqual(db.list_sessions(self.b), [])

    def test_invalid_changes_are_rejected_without_any_effect(self):
        data = self.request()
        for extra in ({"title": " "}, {"title": "x" * 81}, {"pinned": "true"},
                      {"pinned": 1}, {"user_id": self.b}, {"revision": True}, {"revision": -1}):
            self.request("PATCH", expected=422, json={"revision": data["revision"], **extra})
        self.request("PATCH", expected=422, json={"title": "无版本"})
        for extra in ({}, {"title": "ab\nc"}, {"title": "安全\x00标记"}, {"title": None}):
            self.request("PATCH", expected=400, json={"revision": data["revision"], **extra})
        self.assertEqual(self.request(), data)

    def test_new_message_blocks_stale_delete_including_earlier_edits(self):
        initial = self.request()
        changed = self.request("PATCH", json={"revision": initial["revision"], "pinned": True})
        self.request("PATCH", expected=409, json={"revision": initial["revision"], "title": "旧标签页"})
        db.add_message(self.sid, "assistant", "刚生成的内容", user_id=self.a)
        self.request("DELETE", expected=409, params={"revision": changed["revision"]})
        page = self.request(url=self.url + "/messages")
        self.assertEqual(page["messages"][-1]["content"], "刚生成的内容")
        self.request("DELETE", params={"revision": page["session"]["revision"]})
        self.request(expected=404)
        self.assertEqual(db.list_documents(self.a)[0]["id"], self.doc["id"])
        self.assertEqual(db.get_user_usage(self.a)["total_tokens"], 0)
        self.assertIsNone(db.add_message(self.sid, "assistant", "迟到", user_id=self.a))

    def test_old_delete_client_still_works_and_title_only_set_for_default_session(self):
        other = db.create_session(self.a, title="事先命名")
        db.add_message(other["id"], "user", "第一条消息", user_id=self.a)
        self.assertEqual(db.get_session(other["id"], self.a)["title"], "事先命名")
        self.assertTrue(self.request("DELETE")["deleted"])
        self.assertEqual([s["id"] for s in db.list_sessions(self.a)], [other["id"]])

    def test_only_one_concurrent_edit_wins(self):
        barrier = Barrier(2)
        revision = self.request()["revision"]

        def edit(title):
            barrier.wait(timeout=5)
            try:
                return session_store.update_session(self.a, self.sid, revision, title=title)["title"]
            except session_store.SessionChanged:
                return None

        with ThreadPoolExecutor(2) as pool:
            winners = list(filter(None, pool.map(edit, ["一", "二"])))
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.request()["title"], winners[0])
