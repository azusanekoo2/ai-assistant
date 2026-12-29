"""验证原文件快速命中、异步处理、恢复轮询和进度所有权。"""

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
import rag
import upload_index


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "upload.db"),
                                     JWT_SECRET_KEY="a" * 48, EMBEDDING_API_KEY="offline",
                                     EMBEDDING_MODEL="example", EMBEDDING_REVISION=""))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.user, self.other = [db.create_user(name, "unused")["id"] for name in ("owner", "other")]
        self.auth = {"Authorization": f"Bearer {auth.create_access_token(self.user, 'owner')}"}
        self.foreign = {"Authorization": f"Bearer {auth.create_access_token(self.other, 'other')}"}
        self.raw = b"test"
        self.digest = {"sha256": hashlib.sha256(self.raw).hexdigest(), "kind": "text", "size": len(self.raw)}
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.embed.return_value = ([[1., 0.]], "example")

    def probe(self, headers=None, **params):
        return self.client.post("/api/documents/preflight", json={**self.digest, **params},
                                headers=self.auth if headers is None else headers)

    def submit(self, async_mode=False):
        headers = {**self.auth, **({"Prefer": "respond-async"} if async_mode else {})}
        return self.client.post("/api/documents", files={"file": ("manual.md", self.raw)}, headers=headers)

    def pending(self, headers):
        return self.client.get("/api/documents", headers=headers).json()["pending_uploads"]

    def test_digest_is_read_only_authenticated_and_configuration_bound(self):
        self.assertEqual(self.probe(headers={}).status_code, 401)
        for params in ({"sha256": "anything"}, {"kind": "raw"}, {"size": 0}, {"size": rag.MAX_FILE_SIZE + 1}):
            self.assertEqual(self.probe(**params).status_code, 422)
        self.assertEqual(self.probe().json(), {"status": "missing"})
        self.assertEqual(self.pending(self.auth), [])
        original = self.submit().json()
        res = self.probe()
        self.assertEqual(res.json(), {"status": "completed", "document": dict(original, reused=True)})
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertNotIn(self.digest["sha256"], res.text)
        for result in (self.probe(headers=self.foreign), self.probe(kind="pdf"), self.probe(size=33),
                       self.probe(sha256="0" * 64)):
            self.assertEqual(result.json(), {"status": "missing"})
        with patch.object(upload_index, "PARSER_REVISION", "other-rules"):
            self.assertEqual(self.probe().json(), {"status": "missing"})
        for setting in ("EMBEDDING_REVISION", "EMBEDDING_MODEL", "EMBEDDING_BASE_URL"):
            with patch.dict(os.environ, **{setting: "other"}):
                self.assertEqual(self.probe().json(), {"status": "missing"})
        self.assertTrue(db.delete_document(original["id"], self.user))
        self.assertEqual(self.probe().json(), {"status": "missing"})
        self.embed.assert_awaited_once()

    def test_background_receipt_completion_and_reuse(self):
        res = self.submit(async_mode=True)
        self.assertEqual(res.status_code, 202)
        self.assertEqual(res.headers["retry-after"], "5")
        receipt = res.json()
        self.assertEqual(receipt["status"], "pending")
        self.assertEqual(receipt["total_chunks"], 1)
        self.assertEqual(receipt["processed_chunks"], 0)
        url = "/api/documents/uploads/" + receipt["upload_id"]
        self.assertEqual(self.client.get(url, headers=self.foreign).status_code, 404)
        completed = self.client.get(url, headers=self.auth).json()
        self.assertEqual(completed, self.probe().json())
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(self.pending(self.auth), [])
        self.assertEqual(self.submit(async_mode=True).json(), completed["document"])
        self.embed.assert_awaited_once()

    def test_background_failure_drops_claim_and_allows_manual_retry(self):
        self.embed.side_effect = OSError("never-echo-this")
        with self.assertLogs("rag", level="WARNING") as logs:
            res = self.submit(async_mode=True)
        self.assertNotIn("never-echo-this", str(logs.output))
        self.assertEqual(self.probe().json(), {"status": "missing"})
        self.assertEqual(db.list_documents(self.user), [])
        url = "/api/documents/uploads/" + res.json()["upload_id"]
        self.assertEqual(self.client.get(url, headers=self.auth).status_code, 404)
        self.embed.side_effect = None
        self.assertEqual(self.submit().status_code, 200)

    def test_progress_only_for_current_owner_and_reset_on_expiry(self):
        raw = b"x" * 1000
        self.digest.update(sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))
        _, old = rag._prepare_upload(self.user, "first.txt", raw)
        _, new = rag._prepare_upload(self.user, "next.txt", raw)
        with db.get_conn() as conn:
            old.claim(conn)
            self.assertTrue(old.progress(conn, 2))
            self.assertFalse(old.progress(conn, 1))
            self.assertFalse(old.progress(conn, 4))
        db.init_db()
        pending = self.probe().json()
        self.assertEqual(pending, {"status": "pending", "upload_id": old.upload_id,
                                   "total_chunks": 3, "processed_chunks": 2})
        self.assertEqual(self.pending(self.auth), [
            {"upload_id": old.upload_id, "filename": "first.txt", "total_chunks": 3, "processed_chunks": 2},
        ])
        self.assertFalse(self.pending(self.foreign))
        self.assertEqual(self.probe(headers=self.foreign).json(), {"status": "missing"})
        with db.get_conn() as conn:
            conn.execute("UPDATE document_uploads SET expires_at = 0 WHERE user_id=?", (self.user,))
        self.assertFalse(self.pending(self.auth))
        self.assertEqual(self.probe().json(), {"status": "missing"})
        with db.get_conn() as conn:
            new.claim(conn)
            self.assertFalse(old.progress(conn, 3))
            old.release(conn)
        self.assertEqual(self.probe().json(), dict(pending, processed_chunks=0, upload_id=new.upload_id))

    def test_batch_progress_and_background_cancellation(self):
        async def run():
            ready = asyncio.Event()
            tasks = []

            async def block(chunks, *, on_batch, staging):
                await on_batch(32)
                ready.set()
                await asyncio.Event().wait()

            self.embed.side_effect = block
            raw = b"long" * 5000
            receipt = await rag.ingest_document(
                self.user, "batch.md", raw, enqueue=lambda fn, *args: tasks.append(asyncio.create_task(fn(*args)))
            )
            await asyncio.wait_for(ready.wait(), 3)
            with db.get_conn() as conn:
                progress = upload_index.get_status(conn, self.user, receipt["upload_id"])
            self.assertEqual(progress["processed_chunks"], 32)
            self.assertGreater(progress["total_chunks"], 32)
            tasks[0].cancel()
            with self.assertRaises(asyncio.CancelledError):
                await tasks[0]
            self.assertFalse(self.pending(self.auth))
            self.assertFalse(db.list_documents(self.user))

        asyncio.run(run())
