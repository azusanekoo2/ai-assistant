"""删除前核对会话影响。只读本人结构化引用，不按文件名或快照正文猜测关联。"""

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
import document_store


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "refs.db"),
                                     JWT_SECRET_KEY="r" * 41, PYTHON_DOTENV_DISABLED="1"))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a = db.create_user("alice", "unused")["id"]
        self.b = db.create_user("bob", "unused")["id"]
        self.doc_id = db.create_document_with_chunks(
            self.a, "原始标题.txt", 40, "legacy", ["a", "b"], [[1., 2.], [0., 1.]],
        )["id"]
        self.scope = [{"id": self.doc_id, "filename": "原始标题.txt", "focus": {"mode": "overview"}}]
        self.sources = [{"type": "doc", "doc_id": self.doc_id, "chunk_index": i, "content": "仅本人可见"}
                        for i in [1, 2]]
        self.path = "/api/documents/" + self.doc_id + "/references"

    def get(self, uid=None, code=200, **params):
        token = auth.create_access_token(uid or self.a, "alice" if uid is None else "bob")
        r = self.client.get(self.path, headers={"Authorization": "Bearer " + token}, params=params)
        self.assertEqual(r.status_code, code)
        if code == 200:
            self.assertEqual(r.headers["cache-control"], "no-store")
        return r.json()

    def pair(self, uid, title):
        sid = db.create_session(uid)["id"]
        db.add_message(sid, "user", title, user_id=uid, document_scope=self.scope)
        msg = db.add_message(sid, "assistant", "私密回复", user_id=uid, sources=self.sources)
        return sid, msg["id"]

    def test_deduplicates_per_answer_and_survives_rename(self):
        sid, mid = self.pair(self.a, "关联话题")
        db.add_message(sid, "user", "另一个问题，未选资料", user_id=self.a)
        document_store.rename_document(self.a, self.doc_id, "改名.txt")
        usage = self.get()
        self.assertEqual((usage["questions"], usage["answers"], usage["total"]), (1, 1, 1))
        first = usage["sessions"][0]
        self.assertEqual(first["last_message_id"], mid)
        self.assertEqual(first["id"], sid)
        self.assertEqual(first["title"], "关联话题")
        self.assertNotIn("仅本人可见", str(usage))
        self.assertNotIn("私密回复", str(usage))
        self.assertFalse(usage["has_more"])
        db.delete_session(sid, self.a)
        self.assertEqual(self.get()["total"], 0)

    def test_foreign_session_referencing_known_id_cannot_cross_ownership(self):
        self.pair(self.b, "绝不显示")
        self.assertEqual(self.client.get(self.path).status_code, 401)
        self.get(self.b, code=404)
        self.assertEqual(self.get(), {"sessions": [], "total": 0, "questions": 0, "answers": 0, "has_more": False})
        sid, _ = self.pair(self.a, "保留快照")
        self.assertNotIn("绝不显示", str(self.get()))
        db.delete_document(self.doc_id, self.a)
        self.get(code=404)
        self.assertEqual(db.get_messages(sid, user_id=self.a)[-1]["sources"], self.sources)

    def test_same_name_text_or_corrupt_json_does_not_count(self):
        sid = db.create_session(self.a)["id"]
        db.add_message(sid, "user", self.doc_id, user_id=self.a,
                       document_scope=[{"id": "other", "filename": self.doc_id}])
        db.add_message(sid, "assistant", "原始标题.txt", user_id=self.a, sources=[
            {"type": "doc", "doc_id": "other", "filename": "原始标题.txt", "content": self.doc_id},
            {"type": "web", "url": "https://example.invalid/", "doc_id": self.doc_id},
        ])
        for invalid in ['["' + self.doc_id, '{"id":"' + self.doc_id + '"}', '["' + self.doc_id + '"]']:
            msg = db.add_message(sid, "assistant", "原始标题.txt", user_id=self.a)
            with db.get_conn() as conn:
                conn.execute("""UPDATE messages SET sources_json=? WHERE id=? AND session_id IN
                               (SELECT id FROM sessions WHERE user_id=?)""", (invalid, msg["id"], self.a))
        self.assertEqual(self.get()["total"], 0)
        db.add_message(sid, "user", "仅限定", user_id=self.a, document_scope=self.scope)
        self.assertEqual(self.get()["questions"], 1)
        self.assertEqual(self.get()["answers"], 0)

    def test_recent_first_paged_with_full_totals(self):
        pairs = [self.pair(self.a, f"主题 {i}") for i in range(7)]
        sid = pairs[0][0]
        db.add_message(sid, "assistant", "追问", user_id=self.a, sources=self.sources)
        first = self.get()
        self.assertEqual(len(first["sessions"]), 5)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["sessions"][0]["id"], sid)
        last = self.get(offset=5)
        self.assertEqual(len(last["sessions"]), 2)
        self.assertFalse(last["has_more"])
        self.assertEqual(last["answers"], 8)
        self.assertEqual(last["questions"], 7)
        self.assertEqual({item["id"] for item in first["sessions"] + last["sessions"]}, {s for s, _ in pairs})
        self.assertEqual(self.get(offset=11)["total"], 7)
        self.get(code=422, limit=31)
        self.get(code=422, offset=-1)
