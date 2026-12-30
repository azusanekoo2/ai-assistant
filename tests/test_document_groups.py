"""验证资料组保存、跨账号外键、版本冲突及旧文档生命周期。"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db
import document_groups
import document_store
import rag


class GroupTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "DB_PATH": str(Path(folder) / "test.sqlite"),
            "JWT_SECRET_KEY": secrets.token_urlsafe(32),
            "PYTHON_DOTENV_DISABLED": "1",
        }))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a = db.create_user("alice", "unused")["id"]
        self.b = db.create_user("visitor", "unused")["id"]
        self.first = self.seed(self.a, "第一份.md")
        self.second = self.seed(self.a, "第二份.md")
        self.foreign = self.seed(self.b, "别人的绝密手册.md")
        self.enterContext(patch.object(rag, "embed_texts", side_effect=AssertionError))
        self.enterContext(patch.object(main, "get_deepseek_client", side_effect=AssertionError))

    @staticmethod
    def seed(owner, filename):
        return db.create_document_with_chunks(
            owner, filename, 30, "old", [filename + " 原文内容"], [[1., 0.]],
        )["id"]

    def request(self, method="GET", path="", *, uid=None, status=200, **kwargs):
        headers = {}
        if uid != "":
            token = auth.create_access_token(uid or self.a, "offline")
            headers["Authorization"] = f"Bearer {token}"
        url = path if path.startswith("/api/") else "/api/document-groups" + path
        reply = self.client.request(method, url, headers=headers, **kwargs)
        self.assertEqual(reply.status_code, status, reply.text)
        if status == 200:
            self.assertEqual(reply.headers["Cache-Control"], "no-store")
        return reply.json()

    def create(self, name="常用", docs=None, **kwargs):
        ids = docs if docs is not None else [self.second, self.first]
        return self.request("POST", json={"name": name, "document_ids": ids}, **kwargs)

    def test_ordered_members_survive_rename_and_repeated_migrations_without_copying_data(self):
        before = db.get_all_chunks(self.a)
        item = self.create("  维护资料 A   ")
        self.assertEqual(item["name"], "维护资料 A")
        self.assertEqual(item["revision"], 1)
        self.assertEqual([d["id"] for d in item["documents"]], [self.second, self.first])
        self.assertNotIn("原文内容", str(item))
        self.assertNotIn("user_id", item)
        db.init_db()
        db.init_db()
        self.assertEqual(self.request()["groups"], [item])
        document_store.rename_document(self.a, self.first, "资料更新.md")
        current = self.request(path="/" + item["id"], params={"revision": 1})
        self.assertEqual(current["documents"][1], {"id": self.first, "filename": "资料更新.md"})
        self.assertEqual([r["embedding"] for r in before], [r["embedding"] for r in db.get_all_chunks(self.a)])
        self.assertEqual(db.list_sessions(self.a), [])

    def test_unauthenticated_foreign_and_mixed_ownership_fail_without_side_effects(self):
        item = self.create()
        path = "/" + item["id"]
        for method, suffix, args in (
            ("GET", "", {}), ("GET", path, {}),
            ("POST", "", {"json": {"name": "资料", "document_ids": [self.first]}}),
            ("PATCH", path, {"json": {"name": "其他", "revision": 1}}),
            ("DELETE", path, {"params": {"revision": 1}}),
        ):
            self.request(method, suffix, uid="", status=401, **args)
            if suffix:
                hidden = self.request(method, suffix, uid=self.b, status=404, **args)
                self.assertEqual(hidden, self.request(method, "/missing", uid=self.b, status=404, **args))
        self.assertEqual(self.request(uid=self.b)["groups"], [])
        bad = self.create("不可用", [self.first, self.foreign], status=404)
        self.assertEqual(bad, self.create("不可用", ["missing"], status=404))
        self.request("PATCH", path, status=404, json={
            "revision": 1, "name": "不应生效", "document_ids": [self.first, self.foreign],
        })
        self.assertEqual(self.request()["groups"], [item])
        self.assertNotIn("别人的", str(self.request()))

    def test_database_rejects_cross_account_members_even_if_client_validation_is_skipped(self):
        group = self.create(docs=[self.first])["id"]
        for account, doc in ((self.a, self.foreign), (self.b, self.foreign)):
            with self.assertRaises(sqlite3.IntegrityError), db.get_conn() as conn:
                conn.execute(
                    "INSERT INTO document_group_members(user_id,group_id,doc_id,position) VALUES(?,?,?,?)",
                    (account, group, doc, 1),
                )
        with db.get_conn() as conn:
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_names_and_member_bounds(self):
        self.create("  Café  ")
        self.create("cafe\u0301", status=409)
        self.create("CAFÉ", [self.foreign], uid=self.b)
        self.create("A\nB", status=400)
        self.create("   ", status=422)
        self.create("a" * 61, status=422)
        self.create("重复", [self.first, self.first], status=400)
        self.create("空", [], status=422)
        self.create("超出", [self.first] * 11, status=422)
        self.request("POST", status=422, json={"name": "指定所有人", "document_ids": [self.first], "user_id": self.b})
        ids = [self.seed(self.a, f"{i}.txt") for i in range(10)]
        self.assertEqual(len(self.create("全部", ids)["documents"]), 10)
        self.assertEqual(len(self.request()["groups"]), 2)

    def test_changes_require_matching_version_and_deleting_group_preserves_files(self):
        item = self.create()
        path = "/" + item["id"]
        self.request("PATCH", path, status=422, json={"name": "无版本"})
        self.request("PATCH", path, status=422, json={"revision": True, "name": "错误版本"})
        self.request("PATCH", path, status=400, json={"revision": 1})
        new = self.request("PATCH", path, json={"revision": 1, "name": "修改", "document_ids": [self.second]})
        self.assertEqual(new["revision"], 2)
        self.assertEqual([d["id"] for d in new["documents"]], [self.second])
        self.request(path=path, status=409, params={"revision": 1})
        self.request("PATCH", path, status=409, json={"revision": 1, "name": "旧版"})
        self.request("DELETE", path, status=422)
        self.request("DELETE", path, params={"revision": 1}, status=409)
        self.assertEqual(self.request(path=path), new)
        self.request("DELETE", path, params={"revision": 2})
        self.assertEqual(self.request()["groups"], [])
        self.assertEqual(len(db.get_all_chunks(self.a)), 2)
        self.assertEqual(len(db.list_documents(self.a)), 2)

    def test_deleted_documents_are_removed_atomically_and_empty_groups_are_not_expanded(self):
        group = self.create()
        only = self.create("单独", [self.first])
        path = "/" + group["id"]
        single = "/" + only["id"]
        refs = "/api/documents/" + self.first + "/references"
        self.assertEqual(self.request(path=refs)["group_count"], 2)
        self.request(path=refs, uid=self.b, status=404)
        self.assertFalse(db.delete_document(self.first, self.b))
        self.assertEqual(self.request(path=path), group)
        self.assertTrue(db.delete_document(self.first, self.a))
        self.request(path=path, params={"revision": 1}, status=409)
        current = self.request(path=path)
        self.assertEqual(current["revision"], 2)
        self.assertEqual([d["id"] for d in current["documents"]], [self.second])
        self.assertEqual(self.request(path=single)["documents"], [])
        replacement = self.seed(self.a, "第一份.md")
        self.assertEqual(self.request(path=single)["documents"], [])
        restored = self.request("PATCH", single, json={"revision": 2, "document_ids": [replacement]})
        self.assertEqual(restored["documents"][0]["id"], replacement)
        with db.get_conn() as conn:
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_two_writers_do_not_silently_overwrite(self):
        group = self.create()
        barrier = Barrier(2)

        def update(name):
            barrier.wait(timeout=5)
            try:
                document_groups.update_group(self.a, group["id"], 1, name=name)
                return name
            except document_groups.GroupConflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            winners = list(filter(None, pool.map(update, ["一", "二"])))
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.request()["groups"][0]["name"], winners[0])

    def test_failed_member_write_rolls_back_previous_members_and_name(self):
        item = self.create()
        with db.get_conn() as conn:
            conn.execute("""CREATE TRIGGER fail_write BEFORE INSERT ON document_group_members
                           BEGIN SELECT RAISE(ABORT, 'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            document_groups.update_group(self.a, item["id"], 1, name="失败", ids=[self.first])
        self.assertEqual(self.request()["groups"], [item])
