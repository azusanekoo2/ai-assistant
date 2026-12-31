"""相同内容的不同文件字节只在服务端完成核对后，才可以按用户与当前模式快速复用。"""

import asyncio
import hashlib
import os
import sqlite3
from unittest.mock import patch

from tests.semantic_fixtures import SemanticCase
import db
import document_store
import rag
import upload_index


class SourceAliasTests(SemanticCase):
    def setUp(self):
        super().setUp()
        self.wide = self.raw.decode().encode("utf-16")

    def probe(self, raw=None, kind="utf16", hybrid=False, **opts):
        raw = self.wide if raw is None else raw
        path = "/preflight" if hybrid else "/keyword/preflight"
        res = self.send(path, json={"kind": kind, "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}, **opts)
        self.assertEqual(res.status_code, 200)
        for key in ("file_key", "source_key", "embedding_space", "fingerprint", "owner", "upload_id"):
            self.assertNotIn(key, res.json().get("document", {}))
        self.assertEqual(res.headers["cache-control"], "no-store")
        return res.json()

    def submit(self, raw=None, hybrid=False, **opts):
        result = self.send("" if hybrid else "/keyword",
                           files={"file": ("changed.txt", self.wide if raw is None else raw)}, **opts)
        self.assertEqual(result.status_code, 200)
        return result.json()

    def aliases(self, owner=None):
        with db.get_conn() as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT seq, doc_id, file_key FROM document_file_aliases WHERE user_id = ? ORDER BY seq",
                (owner or self.a,),
            )]

    def test_reads_do_not_register_unverified_aliases_or_trust_client_file_kinds(self):
        self.assertEqual(self.probe(), {"status": "missing"})
        preview = self.send("/import/inspect", files={"file": ("check.md", self.wide)})
        self.assertEqual(preview.json()["options"]["keyword"]["id"], self.doc_id)
        self.assertEqual(self.probe(), {"status": "missing"})
        self.assertEqual(self.aliases(), [])
        saved = self.submit()
        self.assertEqual(saved, {**self.doc, "reused": True})
        self.assertEqual(self.probe(), {"status": "completed", "document": saved})
        self.assertEqual(self.probe(self.raw, "text")["document"], saved)
        self.assertEqual(self.probe(hybrid=True), {"status": "missing"})
        for kind in ("pdf", "text", "utf32"):
            self.assertEqual(self.probe(kind=kind), {"status": "missing"})
        self.assertEqual(self.probe(self.wide + b"\0"), {"status": "missing"})
        with patch.object(upload_index, "PARSER_REVISION", "different"):
            self.assertEqual(self.probe(), {"status": "missing"})
        earlier = self.aliases()
        self.assertEqual(len(earlier), 1)
        db.init_db()
        document_store.rename_document(self.a, self.doc_id, "已核对.md")
        self.assertEqual(self.probe()["document"]["filename"], "已核对.md")
        self.assertEqual(self.submit()["filename"], "已核对.md")
        self.assertEqual(self.aliases(), earlier)
        self.embed.assert_not_awaited()

    def test_foreign_key_and_deletion_preserve_the_other_accounts_matching_alias(self):
        self.submit()
        self.assertEqual(self.probe(user=self.b), {"status": "missing"})
        with db.get_conn() as conn, self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO document_file_aliases(user_id, doc_id, file_key) VALUES (?, ?, ?)",
                         (self.b, self.doc_id, "wrong-owner"))
        other = self.submit(self.raw, user=self.b)
        self.assertFalse(other["reused"])
        self.assertNotEqual(self.doc_id, other["id"])
        self.assertEqual(self.submit(user=self.b)["id"], other["id"])
        self.assertNotEqual(self.aliases()[0][2], self.aliases(self.b)[0][2])
        self.assertTrue(db.delete_document(self.doc_id, self.a))
        self.assertEqual(self.probe(), {"status": "missing"})
        self.assertEqual(self.aliases(), [])
        self.assertEqual(self.probe(user=self.b)["document"]["id"], other["id"])
        created = self.submit()
        self.assertFalse(created["reused"])
        self.assertNotEqual(created["id"], self.doc_id)
        with db.get_conn() as conn:
            self.assertEqual(list(conn.execute("PRAGMA foreign_key_check")), [])

    def test_one_file_can_have_independent_keyword_and_multiple_hybrid_targets(self):
        self.submit()
        first = self.submit(self.raw, hybrid=True)
        self.assertFalse(first["reused"])
        self.assertEqual(self.probe(hybrid=True), {"status": "missing"})
        self.assertTrue(self.submit(hybrid=True)["reused"])
        with patch.dict(os.environ, EMBEDDING_REVISION="new"):
            self.assertEqual(self.probe(hybrid=True), {"status": "missing"})
            second = self.submit(self.raw, hybrid=True)
            self.assertNotEqual(first["id"], second["id"])
            self.assertTrue(self.submit(hybrid=True)["reused"])
            self.assertEqual(self.probe(hybrid=True)["document"]["id"], second["id"])
            self.assertEqual(self.probe()["document"]["id"], self.doc_id)
        self.assertEqual(self.probe(hybrid=True)["document"]["id"], first["id"])
        self.assertEqual(self.embed.await_count, 2)
        self.assertEqual(len(self.aliases()), 3)

    def test_follow_in_place_upgrade_rebuild_and_rollback_only_for_the_valid_space(self):
        self.submit()
        self.assertEqual(self.upgrade().status_code, 200)
        self.assertEqual(self.probe(), {"status": "missing"})
        self.assertEqual(self.probe(hybrid=True)["document"]["id"], self.doc_id)
        for key in ("EMBEDDING_MODEL", "EMBEDDING_BASE_URL", "EMBEDDING_REVISION"):
            with patch.dict(os.environ, **{key: "changed"}):
                self.assertEqual(self.probe(hybrid=True), {"status": "missing"})
        with patch.dict(os.environ, EMBEDDING_REVISION="second"):
            plan = self.detail()["semantic_rebuild"]
            self.confirm = {"confirmed": True, "replace_existing": True, "plan_id": plan["plan_id"]}
            self.embed.side_effect = RuntimeError("offline-failure")
            self.assertEqual(self.upgrade().status_code, 502)
            self.assertEqual(self.probe(hybrid=True), {"status": "missing"})
            with patch.dict(os.environ, EMBEDDING_REVISION=""):
                self.assertEqual(self.probe(hybrid=True)["document"]["id"], self.doc_id)
            self.embed.side_effect = self.vectors
            self.assertEqual(self.upgrade().status_code, 200)
            self.assertEqual(self.probe(hybrid=True)["document"]["id"], self.doc_id)
            self.assertEqual(self.probe(self.raw, "text", hybrid=True)["document"]["id"], self.doc_id)
        self.assertEqual(self.probe(hybrid=True), {"status": "missing"})
        self.assertEqual(len(self.aliases()), 1)
        self.assertEqual(self.embed.await_count, 3)

    def test_pre_file_key_keyword_upgrade_keeps_both_the_original_and_the_new_variant(self):
        with db.get_conn() as conn:
            conn.execute("UPDATE document_uploads SET file_key = NULL WHERE user_id = ? AND doc_id = ?",
                         (self.a, self.doc_id))
        self.submit()
        self.assertEqual(self.upgrade().status_code, 200)
        for raw, kind in ((self.wide, "utf16"), (self.raw, "text")):
            self.assertEqual(self.probe(raw, kind, hybrid=True)["document"]["id"], self.doc_id)

    def test_bounded_fifo_and_duplicate_reads_keep_original_digest(self):
        variants = [self.raw + b"\n" * n for n in range(1, 5)]
        with patch.object(upload_index, "MAX_FILE_ALIASES", 3):
            for raw in variants[:3]:
                self.assertTrue(self.submit(raw)["reused"])
            saved = self.aliases()
            self.assertEqual(len(saved), 3)
            self.assertEqual(self.probe(variants[0], "text")["document"]["id"], self.doc_id)
            self.assertTrue(self.submit(variants[0])["reused"])
            self.assertEqual(self.aliases(), saved)
            self.assertTrue(self.submit(variants[-1])["reused"])
            self.assertEqual(len(self.aliases()), 3)
            self.assertEqual(self.probe(variants[0], "text"), {"status": "missing"})
            for raw in [self.raw, *variants[1:]]:
                self.assertEqual(self.probe(raw, "text")["document"]["id"], self.doc_id)
        self.embed.assert_not_awaited()

    def test_concurrent_reuse_has_no_duplicates_or_lost_cap(self):
        async def concurrent():
            return await asyncio.gather(*(
                rag.ingest_document(self.a, "copy.md", self.raw + b" " * (i % 12 + 1), keyword_only=True)
                for i in range(36)
            ))

        with patch.object(upload_index, "MAX_FILE_ALIASES", 6):
            docs = asyncio.run(concurrent())
        self.assertTrue(all(d["reused"] and d["id"] == self.doc_id for d in docs))
        self.assertEqual(len(self.aliases()), 6)
        self.assertEqual(len({r[2] for r in self.aliases()}), 6)
        self.assertEqual(self.probe(self.raw, "text")["document"]["id"], self.doc_id)
        self.assertEqual(len(db.list_documents(self.a)), 1)
        self.embed.assert_not_awaited()
