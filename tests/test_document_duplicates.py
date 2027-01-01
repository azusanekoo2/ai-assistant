"""旧文档与跨索引副本检查。使用有差异的切片序列验证查重的精确性、成本与隔离。"""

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
import rag
import upload_index


class DuplicateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "dup.db"),
                                     JWT_SECRET_KEY="k" * 40, PYTHON_DOTENV_DISABLED="1"))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.alice = db.create_user("alice", "unused")["id"]
        self.bob = db.create_user("bob", "unused")["id"]
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))

    def tearDown(self):
        self.embed.assert_not_awaited()

    def doc(self, chunks, name="相同文件名.md", owner=None, model="legacy"):
        return db.create_document_with_chunks(
            owner or self.alice, name, 100, model, chunks, [[1.0, 0.0]] * len(chunks),
        )["id"]

    def scan(self, owner=None):
        uid = owner or self.alice
        token = auth.create_access_token(uid, "alice" if uid == self.alice else "bob")
        res = self.client.get("/api/documents/duplicates", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertEqual(set(res.json()), {"groups", "skipped"})
        return res.json()

    def test_no_other_account_or_unconfirmed_matches(self):
        self.assertEqual(self.client.get("/api/documents/duplicates").status_code, 401)
        first = self.doc(["保密内容"])
        other = self.doc(["保密内容"], owner=self.bob)
        self.assertEqual(self.scan(), {"groups": [], "skipped": 0})
        self.assertEqual(self.scan(self.bob), {"groups": [], "skipped": 0})
        local = self.doc(["保密内容"], name="副本.txt", model="another")
        foreign = self.doc(["保密内容"], owner=self.bob)
        self.assertEqual(self.scan(), {"groups": [[local, first]], "skipped": 0})
        self.assertEqual(self.scan(self.bob), {"groups": [[foreign, other]], "skipped": 0})
        db.delete_document(local, self.bob)
        self.assertEqual(self.scan()["groups"], [[local, first]])
        db.delete_document(local, self.alice)
        self.assertEqual(self.scan()["groups"], [])

    def test_exact_sequence_even_when_ends_are_identical(self):
        original = ["封面", "a", "bc", "封底"]
        a = self.doc(original)
        self.doc(["封面", "ab", "c", "封底"])
        self.doc(["封面", "bc", "a", "封底"])
        self.doc(["封面", "a", "bc ", "封底"])
        self.doc(["封面", "abc", "封底"])
        b = self.doc(original)
        c = self.doc(original, name="备份.txt")
        self.assertEqual(self.scan()["groups"], [[c, b, a]])

    def test_legacy_keyword_hybrid_identical_and_raw_upload_unchanged(self):
        legacy = self.doc(["旧版命中"])
        headers = {"Authorization": "Bearer " + auth.create_access_token(self.alice, "alice")}
        url = "/api/documents/keyword"
        def send():
            return self.client.post(url, headers=headers,
                                    files={"file": ("手册.txt", "旧版命中".encode())}).json()
        keyword = send()
        self.assertFalse(keyword["reused"])
        before = db.list_documents(self.alice)
        with patch.dict(os.environ, EMBEDDING_REVISION="new-version"):
            result = self.scan()
            self.assertEqual(result["groups"], [[keyword["id"], legacy]])
            self.assertNotIn("旧版命中", str(result))
        self.assertEqual(db.list_documents(self.alice), before)
        self.assertEqual(send()["id"], keyword["id"])
        db.delete_document(legacy, self.alice)
        self.assertEqual(self.scan()["groups"], [])
        self.assertTrue(send()["reused"])

    def test_exclude_inconsistent_legacy_positions(self):
        complete = ["相同首段", "第二段", "第三段"]
        a, b, c, d = [self.doc(complete) for _ in range(4)]
        with db.get_conn() as conn:
            for key, index in ((a, 2), (b, 3)):
                conn.execute("""DELETE FROM doc_chunks WHERE chunk_index=? AND doc_id IN
                                (SELECT id FROM documents WHERE user_id=? AND id=?)""",
                             (index, self.alice, key))
        self.assertEqual(self.scan(), {"groups": [[d, c]], "skipped": 2})

    def test_distinct_ends_or_counts_skip_full_reads_and_foreign_content(self):
        self.doc(["甲", "不应读取", "结尾"])
        self.doc(["甲", "不应读取", "不同结尾"])
        self.doc(["甲", "不应读取", "结尾"], owner=self.bob)
        self.doc(["1"] * 30)
        with patch.object(document_store, "verified_text") as read, patch.object(
            upload_index, "content_fingerprint", wraps=upload_index.content_fingerprint,
        ) as digest:
            self.assertEqual(self.scan(), {"groups": [], "skipped": 0})
            read.assert_not_called()
            self.assertEqual(digest.call_count, 2)

    def test_no_writes_and_no_newly_inserted_docs_in_read_snapshot(self):
        same = ["甲", "中间", "尾"]
        a, b = self.doc(same), self.doc(same)
        inserted = []
        original = upload_index.content_fingerprint

        def during_scan(parts):
            if not inserted:
                inserted.append(self.doc(same))
            return original(parts)

        with patch.object(upload_index, "content_fingerprint", side_effect=during_scan):
            self.assertEqual(self.scan()["groups"], [[b, a]])
        self.assertEqual(self.scan()["groups"], [[inserted[0], b, a]])

    def test_short_documents_count_extra_rows_and_repeated_positions_without_rereading_content(self):
        full = []
        for n in (1, 2):
            text = ["手册", "另一段"][:n]
            original = self.doc(text)
            extra = self.doc(text)
            repeated = self.doc(text)
            copy = self.doc(text)
            with db.get_conn() as conn:
                for key, index in ((extra, n + 1), (repeated, 1)):
                    conn.execute("""INSERT INTO doc_chunks(doc_id,chunk_index,content,embedding)
                                    SELECT id, ?, '手册', X'' FROM documents WHERE id=? AND user_id=?""",
                                 (index, key, self.alice))
            full.insert(0, [copy, original])
        with patch.object(document_store, "_verified_digests", side_effect=AssertionError("unexpected scan")):
            self.assertEqual(self.scan(), {"groups": full, "skipped": 4})

    def test_batched_scan_across_boundaries_preserves_group_order_and_reads_no_vectors(self):
        from contextlib import nullcontext

        keys = [f"key{i:07d}" for i in range(411)]
        with db.get_conn() as conn:
            conn.executemany(
                """INSERT INTO documents(id, user_id, filename, file_size, chunk_count, embedding_model, created_at)
                   VALUES (?, ?, 'copy.md', 3, 3, 'legacy', '2026-01-01')""", ((key, self.alice) for key in keys),
            )
            conn.executemany(
                "INSERT INTO doc_chunks(doc_id,chunk_index,content,embedding) VALUES (?,?,?,X'01')",
                ((key, j, text) for i, key in enumerate(keys)
                 for j, text in enumerate(["第一页", f"内容 {i % 3}", "末页"], 1)),
            )
        foreign = self.doc(["第一页", "内容 2", "末页"], owner=self.bob)
        statements = []
        with db.get_conn() as conn, patch.object(document_store, "get_conn", return_value=nullcontext(conn)):
            conn.set_trace_callback(statements.append)
            scanned = document_store.duplicate_groups(self.alice)
        queries = [q for q in statements if q.lstrip().upper().startswith("SELECT")]
        self.assertEqual(len(queries), 4)
        self.assertTrue(all("user_id" in q and "embedding" not in q for q in queries))
        self.assertEqual(scanned, {"groups": [keys[i::3][::-1] for i in (2, 1, 0)], "skipped": 0})
        with_details = document_store.duplicate_groups(self.alice, details=True)
        self.assertEqual(with_details["groups"], scanned["groups"])
        self.assertNotIn(foreign, str(with_details))
        self.assertEqual({d["id"] for d in with_details["documents"]}, set(keys))

    def test_corrupted_middle_or_tail_after_last_skips_only_affected_candidates(self):
        ids = [self.doc(["封面", "正文", "封底"]) for _ in range(6)]
        with db.get_conn() as conn:
            for key, pos in zip(ids, (0, 2, 3, 4)):
                conn.execute("""INSERT INTO doc_chunks(doc_id,chunk_index,content,embedding)
                                SELECT id, ?, '正文', X'' FROM documents WHERE id=? AND user_id=?""",
                             (pos, key, self.alice))
        self.assertEqual(self.scan(), {"groups": [[ids[5], ids[4]]], "skipped": 4})
