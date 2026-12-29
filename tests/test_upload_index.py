"""离线验证并发上传、索引生命周期和用户隔离。"""

import asyncio
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db
import rag
import upload_index


class UploadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        db.init_db(self.path)
        self.a, self.b = [db.create_user(name, "hash", self.path)["id"] for name in ("a", "b")]
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.embed.return_value = ([[1.0]], rag.get_embedding_config()[2])

    async def send(self, data=b"test", user=None, name="a.txt"):
        return await rag.ingest_document(user or self.a, name, data, self.path)

    async def test_same_content_renamed_and_reopened(self):
        doc = await self.send()
        db.init_db(self.path)
        copy = await self.send(b"test\n", name="other.md")
        self.assertFalse(doc["reused"])
        self.assertEqual(copy, {**doc, "reused": True})
        self.embed.assert_awaited_once()
        self.assertEqual(len(db.get_all_chunks(self.a, self.path)), 1)

    async def test_distinct_users_and_delete_reupload(self):
        a, b = await asyncio.gather(self.send(), self.send(user=self.b))
        self.assertNotEqual(a["id"], b["id"])
        self.assertFalse(db.delete_document(a["id"], self.b, self.path))
        self.assertTrue(db.delete_document(a["id"], self.a, self.path))
        self.assertEqual((await self.send(user=self.b))["id"], b["id"])
        self.assertNotEqual((await self.send())["id"], a["id"])
        self.assertEqual(self.embed.await_count, 3)

    async def test_changed_text_model_or_endpoint(self):
        await self.send()
        await self.send(b"changed")
        with patch.dict("os.environ", EMBEDDING_MODEL="other"):
            await self.send()
        with patch.dict("os.environ", EMBEDDING_BASE_URL="https://example.org"):
            await self.send()
        self.assertEqual(self.embed.await_count, 4)

    async def test_concurrent_identical_uploads(self):
        async def slow(chunks):
            await asyncio.sleep(0.12)
            return [[1.0]], "mock"

        self.embed.side_effect = slow
        docs = await asyncio.gather(*(self.send() for _ in range(12)))
        self.assertEqual(len({d["id"] for d in docs}), 1)
        self.assertEqual(sum(d["reused"] for d in docs), 11)
        self.embed.assert_awaited_once()

    async def test_other_uploads_do_not_wait_and_cancellation_releases_slot(self):
        started = asyncio.Event()

        async def block(chunks):
            if chunks == ["test"]:
                started.set()
                await asyncio.Event().wait()
            return [[1.0]], "mock"

        self.embed.side_effect = block
        task = asyncio.create_task(self.send())
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.wait_for(self.send(b"different"), 2)
        with patch.object(rag, "WAIT_SECONDS", 0), self.assertRaises(rag.UploadBusy):
            await self.send()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.embed.side_effect = None
        self.assertFalse((await self.send())["reused"])

    async def test_cancel_during_claim_leaves_no_slot(self):
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        finish = threading.Event()
        original = upload_index.Upload.claim

        def slow_claim(upload, conn):
            loop.call_soon_threadsafe(started.set)
            finish.wait(2)
            return original(upload, conn)

        with patch.object(upload_index.Upload, "claim", slow_claim):
            task = asyncio.create_task(self.send())
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            loop.call_later(0.05, finish.set)
            with self.assertRaises(asyncio.CancelledError):
                await task
        with db.get_conn(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM document_uploads").fetchone()[0], 0)

    async def test_lease_renewed_while_embedding(self):
        renewed = asyncio.Event()
        loop = asyncio.get_running_loop()
        original = upload_index.Upload.renew

        def renew(upload, conn):
            result = original(upload, conn)
            loop.call_soon_threadsafe(renewed.set)
            return result

        async def slow(chunks):
            await asyncio.wait_for(renewed.wait(), 3)
            return [[1.0]], "mock"

        self.embed.side_effect = slow
        with patch.object(upload_index, "LEASE_SECONDS", 0.6), patch.object(
            upload_index.Upload, "renew", renew
        ):
            doc = await self.send()
        self.assertTrue(renewed.is_set())
        self.assertEqual((await self.send())["id"], doc["id"])

    async def test_invalid_embedding_rolls_back_and_retries(self):
        self.embed.return_value = ([], "mock")
        with self.assertRaises(ValueError):
            await self.send()
        self.assertEqual(db.list_documents(self.a, self.path), [])
        self.embed.return_value = ([[1.0]], "mock")
        self.assertFalse((await self.send())["reused"])

    async def test_failure_releases_slot(self):
        self.embed.side_effect = RuntimeError("provider failed")
        with self.assertRaisesRegex(RuntimeError, "provider failed"):
            await self.send()
        self.embed.side_effect = None
        self.assertFalse((await self.send())["reused"])

    def test_expired_owner_cannot_commit_or_release_replacement(self):
        old, new = [upload_index.Upload.prepare(self.a, ["test"], "url", "model") for _ in range(2)]
        with db.get_conn(self.path) as conn:
            old.claim(conn)
            conn.execute("UPDATE document_uploads SET expires_at = 0")
            new.claim(conn)
            old.release(conn)
            self.assertTrue(new.renew(conn))
        with self.assertRaises(RuntimeError):
            db.create_document_with_chunks(self.a, "a.txt", 4, "model", ["test"],
                                           [[1.0]], self.path, upload=old)
        self.assertEqual(db.list_documents(self.a, self.path), [])
        self.assertEqual(db.get_all_chunks(self.a, self.path), [])
