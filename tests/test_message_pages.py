"""离线验证长对话向前翻页、历史消息和搜索都绑定当前用户与会话。"""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db


class MessagePages(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(folder.name) / "pages.db"),
                                     JWT_SECRET_KEY="i" * 48, PYTHON_DOTENV_DISABLED="1"))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(n, "unused")["id"] for n in ("alpha", "beta")]
        self.first, self.second, self.outside = [
            db.create_session(uid)["id"] for uid in (self.a, self.a, self.b)
        ]

    def get(self, sid, user=None, **params):
        headers = {"Authorization": "Bearer " + auth.create_access_token(user or self.a, "test")}
        return self.client.get(f"/api/sessions/{sid}/messages", params=params, headers=headers)

    def test_keyset_pagination_preserves_all_fields_on_appends(self):
        expected = []
        for index in range(37):
            role = "user" if index % 2 == 0 else "assistant"
            message = db.add_message(self.first, role, f"item {index}", user_id=self.a,
                                     document_scope=[{"id": "ref", "filename": "doc.md"}] if role == "user" else [],
                                     sources=[{"chunk_index": index}], trace={"rounds": 1}, completion_tokens=index)
            expected.append(message)
            if index % 3 == 0:
                db.add_message(self.second, role, "do not include", user_id=self.a)
                db.add_message(self.outside, role, "unrelated", user_id=self.b)
        self.assertEqual(self.get(self.first).json()["messages"], expected)
        latest = self.get(self.first, limit=10).json()
        self.assertEqual(latest["messages"], expected[-10:])
        self.assertTrue(latest["has_more"])
        self.assertEqual(latest["before_id"], expected[-10]["id"])
        db.add_message(self.first, "assistant", "later", user_id=self.a)
        cursor = latest
        actual = latest["messages"]
        for _ in range(4):
            if not cursor["has_more"]:
                break
            cursor = self.get(self.first, before_id=cursor["before_id"], limit=10).json()
            actual = cursor["messages"] + actual
        self.assertIsNone(cursor["before_id"])
        self.assertFalse(cursor["has_more"])
        self.assertEqual(actual, expected)
        self.assertEqual(self.get(self.first, before_id=expected[0]["id"]).json()["messages"], [])
        self.assertEqual(self.get(self.first, limit=1).json()["messages"][0]["content"], "later")
        db.init_db()
        self.assertEqual(len(self.get(self.first, limit=99).json()["messages"]), 38)

    def test_page_ownership_and_input_ranges(self):
        for sid in (self.first, self.second):
            self.assertEqual(self.get(sid, self.b, before_id=999999).status_code, 404)
            self.assertEqual(self.get(sid, self.a, limit=1).json()["messages"], [])
        self.assertEqual(self.get(self.outside).status_code, 404)
        self.assertEqual(self.client.get(f"/api/sessions/{self.first}/messages?limit=20").status_code, 401)
        for params in ({"limit": 0}, {"limit": 101}, {"before_id": -1}, {"before_id": 2**63}):
            self.assertEqual(self.get(self.first, **params).status_code, 422)
        db.delete_session(self.first, self.a)
        self.assertEqual(self.get(self.first, limit=20).status_code, 404)

    def test_search_literal_percent_and_case_remain_scoped(self):
        for sid, owner in ((self.first, self.a), (self.outside, self.b)):
            for _ in range(2):
                db.add_message(sid, "assistant", "on duty AB-12 配额 50%_today", user_id=owner)
        db.add_message(self.second, "user", "普通会话", user_id=self.a)
        for query in ("%", "_", "配额", "ab-12", "50%_Today"):
            self.assertEqual([s["id"] for s in db.search_sessions(self.a, query)], [self.first])
            self.assertEqual([s["id"] for s in db.search_sessions(self.b, query)], [self.outside])
        self.assertEqual(db.search_sessions(self.a, "f" * 60000), [])
