"""仅显式确认的语义升级能调用模型。保留 ID、引用、名称和失败前的关键词资料。"""

import asyncio
import hashlib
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
import semantic_index
import upload_index


class SemanticTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "semantic.db"),
                                     EMBEDDING_MODEL="example", EMBEDDING_BASE_URL="https://local.invalid",
                                     JWT_SECRET_KEY="b" * 48, EMBEDDING_REVISION="", EMBEDDING_API_KEY="offline",
                                     PYTHON_DOTENV_DISABLED="1"))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(name, "unused")["id"] for name in ("alice", "bob")]
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.embed.side_effect = self.vectors
        self.raw = ("值班手册\n\n" + "z" * 2000).encode()
        self.doc = self.send("/keyword", files={"file": ("original.md", self.raw)}).json()
        self.doc_id = self.doc["id"]
        self.route = "/" + self.doc_id + "/semantic"
        self.plan = self.detail()["semantic_upgrade"]
        self.confirm = {"confirmed": True, "plan_id": self.plan["plan_id"]}

    @staticmethod
    async def vectors(texts):
        return [[1.0, 2.0] for _ in texts], "example"

    def send(self, path, method="post", user=None, background=False, **options):
        headers = {"Authorization": f"Bearer {auth.create_access_token(user or self.a, 'owner')}"}
        if background:
            headers["Prefer"] = "respond-async"
        return self.client.request(method, "/api/documents" + path, headers=headers, **options)

    def upgrade(self, **opts):
        return self.send(self.route, json=self.confirm, **opts)

    def detail(self):
        return self.send("/" + self.doc_id + "/chunks", "get").json()

    def assert_original(self):
        self.assertEqual(db.list_documents(self.a), [{k: v for k, v in self.doc.items() if k != "reused"}])
        self.assertTrue(all(not item["embedding"] for item in db.get_all_chunks(self.a)))
        with db.get_conn() as conn:
            self.assertFalse(upload_index.list_pending(conn, self.a))
            n = conn.execute("SELECT count(*) FROM document_uploads WHERE user_id=?", (self.a,)).fetchone()[0]
            self.assertEqual(n, 1)

    def test_confirm_and_claim_are_both_bound_to_identity_and_current_plan(self):
        self.assertEqual(self.client.post("/api/documents" + self.route, json=self.confirm).status_code, 401)
        self.assertEqual(self.upgrade(user=self.b).status_code, 404)
        self.assertEqual(self.send("/missing/semantic", json=self.confirm).status_code, 404)
        for confirmed, code in ((False, 400), ("true", 422), (1, 422)):
            res = self.send(self.route, json=dict(self.confirm, confirmed=confirmed))
            self.assertEqual(res.status_code, code)
        for field in ("EMBEDDING_MODEL", "EMBEDDING_BASE_URL", "EMBEDDING_REVISION"):
            with patch.dict(os.environ, **{field: "changed"}):
                self.assertEqual(self.upgrade().status_code, 409)
        with patch.object(rag, "EMBED_BATCH_SIZE", 2):
            self.assertEqual(self.upgrade().status_code, 409)
            self.assertEqual(self.detail()["semantic_upgrade"]["batches"], 3)
        with patch.dict(os.environ, EMBEDDING_API_KEY=""):
            self.assertNotIn("semantic_upgrade", self.detail())
            self.assertEqual(self.upgrade().status_code, 400)
        self.embed.assert_not_awaited()
        self.assert_original()

    def test_preserves_references_and_late_name_and_deduplicates_hybrid_uploads(self):
        before = db.get_all_chunks(self.a)
        self.assertEqual(self.plan["model"], "example")
        self.assertEqual(self.plan["chunk_count"], len(before))
        self.assertEqual(self.plan["batches"], 1)
        self.assertNotIn("local.invalid", str(self.plan))
        document_store.rename_document(self.a, self.doc_id, "final.md")
        res = self.upgrade()
        self.assertEqual(res.status_code, 200, res.text)
        doc = res.json()
        self.assertEqual(doc["id"], self.doc_id)
        self.assertEqual(doc["filename"], "final.md")
        self.assertEqual(doc["index_mode"], "hybrid")
        self.assertFalse(doc["reused"])
        self.assertEqual(doc["created_at"], self.doc["created_at"])
        self.assertEqual(self.upgrade().json(), dict(doc, reused=True))
        after = db.get_all_chunks(self.a)
        for old, new in zip(before, after, strict=True):
            self.assertTrue(new["embedding"])
            for key in ("id", "doc_id", "content", "chunk_index"):
                self.assertEqual(old[key], new[key])
        self.assertTrue(self.detail()["document"]["index_compatible"])
        self.assertNotIn("semantic_upgrade", self.detail())
        digest = {"kind": "text", "size": len(self.raw), "sha256": hashlib.sha256(self.raw).hexdigest()}
        self.assertEqual(self.send("/keyword/preflight", json=digest).json(), {"status": "missing"})
        self.assertEqual(self.send("/preflight", json=digest).json()["document"], dict(doc, reused=True))
        self.assertEqual(self.send("/preflight", json=digest, user=self.b).json(), {"status": "missing"})
        self.assertEqual(self.send("", files={"file": ("another.txt", self.raw)}).json(), dict(doc, reused=True))
        self.assertEqual(len(db.list_documents(self.a)), 1)
        self.embed.assert_awaited_once()
        self.assertEqual(self.embed.await_args.args[0], [row["content"] for row in before])

    def test_failed_or_partial_vectors_leave_original_searchable_and_can_retry(self):
        self.embed.side_effect = RuntimeError("private-service-error")
        res = self.upgrade()
        self.assertEqual(res.status_code, 502)
        self.assertNotIn("private", res.text)
        self.assert_original()
        self.embed.side_effect = None
        self.embed.return_value = ([[1.0, 0.0]], "example")
        self.assertEqual(self.upgrade().status_code, 502)
        self.assert_original()
        self.assertEqual(len(asyncio.run(rag.hybrid_search(self.a, "值班"))), 1)
        self.embed.side_effect = self.vectors
        receipt = self.upgrade(background=True)
        self.assertEqual(receipt.status_code, 202)
        url = "/uploads/" + receipt.json()["upload_id"]
        self.assertEqual(self.send(url, "get").json()["document"]["id"], self.doc_id)
        self.assertEqual(self.send(url, "get", user=self.b).status_code, 404)

    def test_existing_target_never_merges_or_charges_again(self):
        other = self.send("", files={"file": ("separate.txt", self.raw)}).json()
        self.assertNotEqual(other["id"], self.doc_id)
        for _ in range(2):
            self.assertEqual(self.upgrade().status_code, 409)
        self.assertEqual(len(db.list_documents(self.a)), 2)
        self.assertEqual(self.detail()["document"]["index_mode"], "keyword")
        self.embed.assert_awaited_once()

    def test_while_processing_rename_and_duplicate_only_one_embedding(self):
        async def run():
            ready, finish = asyncio.Event(), asyncio.Event()

            async def slow(texts):
                ready.set()
                await finish.wait()
                return await self.vectors(texts)

            self.embed.side_effect = slow
            args = (self.a, self.doc_id, self.plan["plan_id"])
            task = asyncio.create_task(rag.upgrade_document(*args))
            await asyncio.wait_for(ready.wait(), 3)
            self.assertEqual(self.detail()["document"]["index_mode"], "keyword")
            document_store.rename_document(self.a, self.doc_id, "new.md")
            with db.get_conn() as conn:
                pending, = upload_index.list_pending(conn, self.a)
                self.assertFalse(upload_index.list_pending(conn, self.b))
                self.assertEqual(pending["upgrade_id"], self.doc_id)
            with self.assertRaises(rag.UploadBusy) as err:
                await rag.upgrade_document(*args)
            self.assertEqual(err.exception.upload_id, pending["upload_id"])
            finish.set()
            doc = await task
            self.assertEqual(doc["filename"], "new.md")
            self.assertEqual(doc["id"], self.doc_id)
            self.embed.assert_awaited_once()

        asyncio.run(run())

    def test_document_deleted_during_upgrade_is_never_recreated(self):
        async def delete(texts):
            self.assertTrue(db.delete_document(self.doc_id, self.a))
            return await self.vectors(texts)

        self.embed.side_effect = delete
        self.assertEqual(self.upgrade().status_code, 409)
        self.assertEqual(db.list_documents(self.a), [])
        self.assertFalse(db.get_all_chunks(self.a))
        with db.get_conn() as conn:
            self.assertFalse(upload_index.list_pending(conn, self.a))

    def test_expired_job_cannot_replace_new_owner(self):
        _, endpoint, model = rag.get_embedding_config()
        args = self.a, self.doc_id, self.plan["plan_id"], endpoint, model, rag.EMBED_BATCH_SIZE
        _, chunks, old = semantic_index.prepare(*args)
        _, _, new = semantic_index.prepare(*args)
        with db.get_conn() as conn:
            old.claim(conn)
            conn.execute("UPDATE document_uploads SET expires_at=0 WHERE user_id=? AND upgrade_id=?",
                         (self.a, self.doc_id))
            new.claim(conn)
        blobs = [[1., 0.] for _ in chunks]
        with self.assertRaises(upload_index.IndexConflict):
            semantic_index.publish(old, chunks, blobs, model)
        with db.get_conn() as conn:
            old.release(conn)
            self.assertTrue(new.renew(conn))
        self.assertEqual(semantic_index.publish(new, chunks, blobs, model)["id"], self.doc_id)

    def test_stale_configuration_and_incomplete_sql_write_leave_no_new_vectors(self):
        def mismatch_and_retry():
            _, endpoint, model = rag.get_embedding_config()
            args = self.a, self.doc_id, self.plan["plan_id"], endpoint, model, rag.EMBED_BATCH_SIZE
            _, chunks, upload = semantic_index.prepare(*args)
            with db.get_conn() as conn:
                upload.claim(conn)
            changed = [*chunks[:-1], "different"]
            with self.assertRaises(upload_index.IndexConflict):
                semantic_index.publish(upload, changed, [[1., 1.]] * len(chunks), model)
            with db.get_conn() as conn:
                upload.release(conn)

        mismatch_and_retry()
        self.assert_original()
        scheduled = []
        asyncio.run(rag.upgrade_document(
            self.a, self.doc_id, self.plan["plan_id"], enqueue=lambda *args: scheduled.append(args),
        ))
        (fn, *args), = scheduled
        with patch.dict(os.environ, EMBEDDING_BASE_URL="https://other.invalid"), self.assertLogs("rag"):
            asyncio.run(fn(*args))
        self.embed.assert_not_awaited()
        self.assert_original()
        self.assertEqual(self.upgrade().status_code, 200)
