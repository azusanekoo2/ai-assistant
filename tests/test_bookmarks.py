"""本人收藏的可见性、片段关联、备注与删除冲突。"""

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
import bookmark_store
import db
import document_focus
import document_groups
import rag
import session_store


class BookmarkTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "DB_PATH": str(Path(folder) / "test.db"), "EMBEDDING_API_KEY": "",
            "JWT_SECRET_KEY": secrets.token_urlsafe(32), "PYTHON_DOTENV_DISABLED": "1",
        }))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(name, "unused")["id"] for name in ("first", "second")]
        self.d, self.e, self.other = [
            db.create_document_with_chunks(
                user, name, 99, "old", ["业务说明", "税率 5%_B", "手工核对", "四", "五", "六", "末页"],
                [[1., 2.]] * 7,
            )["id"] for user, name in ((self.a, "我的记录.md"), (self.a, "另一份.md"), (self.b, "他的记录.md"))
        ]
        self.path = "/api/documents/" + self.d
        self.loc = self.path + "/chunks/2/bookmark"
        self.before = db.get_all_chunks(self.a)
        self.embed = self.enterContext(patch.object(rag, "embed_texts", side_effect=AssertionError("不应调用向量服务")))

    def request(self, method, path, *, expected=200, user=None, **options):
        headers = {}
        if user != "":
            headers["Authorization"] = "Bearer " + auth.create_access_token(user or self.a, "reader")
        response = self.client.request(method, path, headers=headers, **options)
        self.assertEqual(response.status_code, expected, response.content[:140])
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def create(self, index=2, note="个人批注", doc=None, **options):
        return self.request("POST", "/api/bookmarks",
                            json={"doc_id": doc or self.d, "chunk_index": index, "note": note}, **options)

    def search(self, expected=200, user=None, **body):
        return self.request("POST", "/api/bookmarks/search", user=user, expected=expected, json=body)

    def refs(self):
        return self.request("GET", self.path + "/references")

    def test_read_marks_and_notes_are_private_and_never_enter_retrieval_or_question(self):
        self.assertIsNone(self.request("GET", self.loc)["id"])
        item = self.create(note="  个人批注\r\n第二行 😀 ")
        self.assertEqual(item["note"], "个人批注\n第二行 😀")
        self.assertEqual(item["revision"], 1)
        self.assertNotIn("chunk_id", item)
        self.assertNotIn("user_id", item)
        self.assertEqual(self.request("GET", self.loc), item)
        self.create(7, "")
        page = self.request("GET", self.path + "/chunks")
        self.assertEqual(page["bookmarks"], [{"chunk_index": 2, "has_note": True}])
        self.assertNotIn("个人批注", str(page))
        last = self.request("GET", self.path + "/chunks?page=2")
        self.assertEqual(last["bookmarks"], [{"chunk_index": 7, "has_note": False}])
        page = self.request("POST", self.path + "/chunks", json={"query": "末页"})
        self.assertEqual(page["bookmarks"], [{"chunk_index": 7, "has_note": False}])
        self.assertNotIn("个人批注", str(self.request("GET", "/api/documents")))
        self.assertNotIn("个人批注", str(self.refs()))
        self.assertFalse(self.request("POST", "/api/documents/search", json={"query": "个人批注"})["documents"])
        diff = self.request("POST", "/api/documents/compare", json={"document_ids": [self.d, self.e], "include_equal": True})
        self.assertNotIn("个人批注", str(diff))
        scope, sources = document_focus.read(self.a, [self.d], document_focus.Chunk(mode="chunk", chunk_index=2))
        self.assertNotIn("个人批注", str(scope) + document_focus.prompt("解释", sources))
        self.assertEqual(db.get_all_chunks(self.a), self.before)
        self.assertEqual(db.list_sessions(self.a), [])
        self.embed.assert_not_called()

    def test_cross_user_and_missing_look_identical(self):
        item = self.create()
        edit = "/api/bookmarks/" + item["id"]
        for method, path, missing, kwargs in (
            ("GET", self.loc, self.loc.replace(self.d, "missing"), {}),
            ("PATCH", edit, "/api/bookmarks/missing", {"json": {"revision": 1, "note": "替换"}}),
            ("DELETE", edit + "?revision=1", "/api/bookmarks/missing?revision=1", {}),
        ):
            self.request(method, path, user="", expected=401, **kwargs)
            denied = self.request(method, path, user=self.b, expected=404, **kwargs)
            missing = self.request(method, missing, user=self.b, expected=404, **kwargs)
            self.assertEqual(denied, missing)
        self.create(expected=404, user=self.b)
        self.create(expected=401, user="")
        self.create(doc="missing", expected=404)
        self.create(index=8, expected=404)
        self.search(user="", expected=401)
        self.assertEqual(self.search(user=self.b)["bookmarks"], [])
        self.search(expected=404, document_ids=[self.d, self.other])
        self.request("DELETE", self.path + "?bookmark_revision=1", user=self.b, expected=404)
        self.assertEqual(self.request("GET", self.loc), item)

    def test_search_empty_filters_exact_match_and_renamed_original(self):
        first = self.create(1, "核实 R-30")
        second = self.create(2, "   ")
        last = self.create(7, "待更新", self.e)
        self.assertEqual(self.search(query="5%_b")["bookmarks"], [second])
        self.assertFalse(self.search(query="5%_A")["bookmarks"])
        self.assertEqual(self.search(query=" r-30 ")["bookmarks"], [first])
        self.assertEqual(self.search(document_ids=[self.d, self.d], only_notes=True)["bookmarks"], [first])
        self.assertEqual(self.search(document_ids=[self.d, self.e])["total"], 3)
        self.assertEqual(self.search(query="另一份")["bookmarks"], [last])
        first_page = self.search(limit=2)
        second_page = self.search(limit=2, offset=2)
        self.assertTrue(first_page["has_more"])
        self.assertFalse(second_page["has_more"])
        self.assertEqual(first_page["bookmarks"] + second_page["bookmarks"], [last, second, first])
        self.assertFalse(self.search(offset=7)["bookmarks"])
        self.request("PATCH", self.path, json={"filename": "改过的名称.md"})
        self.assertEqual(self.search(query="改过")["total"], 2)
        self.assertEqual(self.request("GET", self.loc)["id"], second["id"])
        self.assertEqual(self.request("GET", self.loc)["filename"], "改过的名称.md")
        db.init_db()
        self.assertEqual(self.search()["total"], 3)

    def test_input_validation_including_no_extra_identity_fields(self):
        for body in ({"doc_id": self.d, "chunk_index": True}, {"doc_id": self.d, "chunk_index": 0},
                     {"doc_id": self.d, "chunk_index": 1, "user_id": self.b},
                     {"doc_id": self.d, "chunk_index": 1, "note": "很" * 2001}):
            invalid = self.request("POST", "/api/bookmarks", expected=422, json=body)
            self.assertNotIn(self.b, str(invalid))
        self.create(note="坏\x00备注", expected=400)
        for body in ({"document_ids": []}, {"document_ids": ["one"] * 11}, {"offset": -1},
                     {"query": "长" * 121}, {"only_notes": "true"}, {"user_id": self.b}, {"limit": 31}):
            self.search(expected=422, **body)
        item = self.create(note="x" * 2000)
        path = "/api/bookmarks/" + item["id"]
        self.request("DELETE", path, expected=422)
        self.request("PATCH", path, json={"note": "改写"}, expected=422)
        self.request("PATCH", path, json={"revision": 1, "note": "改写", "doc_id": self.e}, expected=422)
        self.assertEqual(self.request("GET", self.loc), item)

    def test_bookmark_revision_prevents_stale_replacement_and_stale_recreation(self):
        item = self.create()
        link = "/api/bookmarks/" + item["id"]
        self.create(note="不能覆盖", expected=409)
        self.assertEqual(self.request("PATCH", link, json={"revision": 1, "note": "个人批注"}), item)
        revised = self.request("PATCH", link, json={"revision": 1, "note": "最新备注"})
        self.assertEqual(revised["revision"], 2)
        self.assertEqual(revised["created_at"], item["created_at"])
        self.request("PATCH", link, json={"revision": 1, "note": "旧备注"}, expected=409)
        self.request("DELETE", link + "?revision=1", expected=409)
        self.assertEqual(self.request("GET", self.loc), revised)
        self.request("DELETE", link + "?revision=2")
        self.assertIsNone(self.request("GET", self.loc)["id"])
        new = self.create(note="重新收藏")
        self.assertNotEqual(new["id"], item["id"])
        self.request("DELETE", link + "?revision=1", expected=404)
        self.assertEqual(self.request("GET", self.loc), new)
        self.assertEqual(self.refs()["bookmark_revision"], 4)

    def test_document_delete_protects_new_and_edited_notes_until_reconfirmed(self):
        group = document_groups.create_group(self.a, "测试组", [self.d, self.e])
        self.assertNotIn("bookmark_count", self.refs())
        item = self.create()
        old = self.refs()
        self.create(1, "")
        self.request("DELETE", self.path, expected=409)
        self.request("DELETE", self.path, params={"bookmark_revision": old["bookmark_revision"]}, expected=409)
        another = self.create(doc=self.e)
        state = self.refs()
        self.assertEqual((state["bookmark_count"], state["note_count"]), (2, 1))
        self.assertEqual(state["group_count"], 1)
        self.assertNotIn("个人批注", str(state))
        bookmark_store.update(self.a, item["id"], 1, "刚刚更改")
        self.request("DELETE", self.path, params={"bookmark_revision": state["bookmark_revision"]}, expected=409)
        self.assertEqual(document_groups.get_group(self.a, group["id"]), group)
        self.assertEqual(self.request("GET", self.loc)["note"], "刚刚更改")
        self.assertEqual(db.get_all_chunks(self.a), self.before)
        self.request("DELETE", self.path, params={"bookmark_revision": self.refs()["bookmark_revision"]})
        self.request("GET", self.loc, expected=404)
        self.assertEqual(self.search()["bookmarks"], [another])
        self.assertEqual(len(document_groups.get_group(self.a, group["id"])["documents"]), 1)
        self.assertEqual(len(db.list_documents(self.b)), 1)
        self.assertEqual(len(db.get_all_chunks(self.b)), 7)
        with db.get_conn() as conn:
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertFalse(conn.execute("SELECT 1 FROM document_bookmarks WHERE user_id=? AND doc_id=?",
                                          (self.a, self.d)).fetchone())

    def test_composite_foreign_keys_reject_cross_account_and_cross_document_chunks(self):
        with db.get_conn() as conn:
            def key(user, doc):
                return conn.execute("""SELECT c.id FROM doc_chunks c JOIN documents d ON c.doc_id=d.id
                                       WHERE d.user_id=? AND d.id=? LIMIT 1""", (user, doc)).fetchone()[0]

            for doc_id, chunk in (
                (self.d, key(self.a, self.e)), (self.d, key(self.b, self.other)), (self.other, key(self.b, self.other)),
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        """INSERT INTO document_bookmarks(user_id,id,doc_id,chunk_id,created_at,updated_at)
                           VALUES (?,?,?,?,?,?)""", (self.a, "forged", doc_id, chunk, "now", "now"),
                    )
        self.assertEqual(self.search()["total"], 0)

    def test_simultaneous_creates_and_edits_have_one_winner_each(self):
        def racing(fn):
            barrier = Barrier(2)

            def run(text):
                barrier.wait(timeout=5)
                try:
                    return fn(text)
                except bookmark_store.BookmarkConflict:
                    return None

            with ThreadPoolExecutor(max_workers=2) as pool:
                winners = list(filter(None, pool.map(run, ["来自一号页面", "来自二号页面"])))
                self.assertEqual(len(winners), 1)
                return winners[0]

        single = racing(lambda note: bookmark_store.create(self.a, self.d, 5, note))
        changed = racing(lambda note: bookmark_store.update(self.a, single["id"], 1, "修改 " + note))
        self.assertEqual(changed["revision"], 2)
        self.assertEqual(self.search()["bookmarks"], [changed])
        self.assertEqual(self.refs()["bookmark_count"], 1)
        self.assertEqual(self.refs()["bookmark_revision"], 2)

    def test_document_delete_and_new_bookmark_do_not_silently_lose_a_successful_write(self):
        barrier = Barrier(2)

        def remove():
            barrier.wait(timeout=5)
            try:
                return db.delete_document(self.d, self.a)
            except bookmark_store.BookmarkConflict:
                return False

        def save():
            barrier.wait(timeout=5)
            try:
                return bookmark_store.create(self.a, self.d, 1, "并发保存")
            except bookmark_store.BookmarkMissing:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            deleting = pool.submit(remove)
            saving = pool.submit(save)
            deleted, saved = deleting.result(), saving.result()
        self.assertNotEqual(deleted, bool(saved))
        self.assertEqual(self.search()["bookmarks"], [saved] if saved else [])
        self.assertEqual(bool(session_store.document_references(self.a, self.d)), bool(saved))
