"""离线检查临时向量的完整性、取消、跨账号并行与旧切片指纹兼容性。"""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db
import rag
import upload_index
import vector_data


class StagingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, EMBEDDING_API_KEY="offline",
                                     DB_PATH=str(Path(tmp.name) / "test.db")))
        db.init_db()
        self.a, self.b = [db.create_user(name, "unused")["id"] for name in ("a", "b")]
        self.enterContext(patch.object(rag, "EMBED_BATCH_SIZE", 2))
        self.enterContext(patch.object(vector_data, "SPOOL_LIMIT", 1))
        self.files = []
        original = tempfile.TemporaryFile

        def track(*args, **kwargs):
            file = original(*args, **kwargs)
            self.files.append(file)
            return file

        self.enterContext(patch.object(tempfile, "TemporaryFile", track))
        client = self.enterContext(patch.object(rag, "AsyncOpenAI")).return_value
        self.create = client.__aenter__.return_value.embeddings
        self.create.create = self.embed

    async def embed(self, *, model, input):
        return SimpleNamespace(data=[
            SimpleNamespace(index=i, embedding=[ord(input[i][0]), len(input[i])])
            for i in reversed(range(len(input)))
        ])

    async def send(self, uid, char):
        return await rag.ingest_document(uid, "long.txt", char * 1800)

    def assert_released(self, uid):
        self.assertFalse(db.list_documents(uid))
        self.assertFalse(db.get_all_chunks(uid))
        with db.get_conn() as conn:
            row = conn.execute("SELECT 1 FROM document_uploads WHERE user_id=?", (uid,)).fetchone()
            self.assertIsNone(row)
        self.assertTrue(self.files and all(f.closed for f in self.files))

    async def test_independent_temporary_files_preserve_order_and_close(self):
        results = await asyncio.gather(self.send(self.a, b"a"), self.send(self.b, b"b"))
        self.assertEqual(len(self.files), 2)
        self.assertTrue(all(f.closed for f in self.files))
        for result, uid, char in zip(results, (self.a, self.b), ("a", "b"), strict=True):
            rows = db.get_all_chunks(uid)
            self.assertEqual(len(rows), result["chunk_count"])
            self.assertEqual([r["chunk_index"] for r in rows], list(range(1, len(rows) + 1)))
            for row in rows:
                self.assertEqual(row["doc_id"], result["id"])
                vector = np.frombuffer(row["embedding"], dtype=np.float32)
                self.assertEqual(list(vector), [ord(char), len(row["content"])])
        self.assertTrue((await self.send(self.b, b"b"))["reused"])
        self.assertEqual(len(self.files), 2)

    async def test_truncated_stage_rolls_back_all_rows_including_lease(self):
        original = vector_data.StagedVectors.blobs

        def truncate(staging):
            staging._file.truncate(9)
            return original(staging)

        with patch.object(vector_data.StagedVectors, "blobs", truncate), self.assertRaises(OSError):
            await self.send(self.a, b"a")
        self.assert_released(self.a)
        self.assertFalse((await self.send(self.a, b"a"))["reused"])

    async def test_cancel_during_batch_write_waits_for_worker_then_closes(self):
        original = vector_data.StagedVectors.append_batch
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()
        finish = threading.Event()
        closed = []

        def blocked(staging, items):
            original(staging, items)
            loop.call_soon_threadsafe(ready.set)
            finish.wait(3)
            closed.append(staging._file.closed)

        with patch.object(vector_data.StagedVectors, "append_batch", blocked):
            task = asyncio.create_task(self.send(self.a, b"a"))
            await asyncio.wait_for(ready.wait(), 3)
            task.cancel()
            loop.call_later(0.05, finish.set)
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(closed, [False])
        self.assert_released(self.a)

    async def test_error_after_rollover_closes_and_releases(self):
        calls = 0

        async def fail_later(**params):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("provider unavailable")
            return await self.embed(**params)

        self.create.create = fail_later
        with self.assertRaises(OSError):
            await self.send(self.a, b"a")
        self.assert_released(self.a)

    def test_stream_digest_matches_previous_json_encoding_byte_for_byte(self):
        chunks = ['中文"\n\r\t', 'a\\b💬', '\u0000', 'Z' * 500] * 128
        endpoint, model = 'https://example.invalid/中/?v="', 'a-model'
        for revision in ("", "v2"):
            with patch.dict(os.environ, EMBEDDING_REVISION=revision):
                for data in ([], chunks[:1], chunks):
                    values = [endpoint, model] + ([revision] if revision else []) + [data]
                    digest = hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()
                    self.assertEqual(upload_index.fingerprint(endpoint, model, iter(data)), digest)

    def test_old_chunk_boundaries_for_mixed_line_endings_and_fragments(self):
        # 对照未改动的去重版，切片边界改变将影响计费及历史引用。
        examples = [
            ("这是第一行！\r\n\r\n\r在测试中文。？\n第二段" * 20, 12, 4,
             "163f8e4d9f00366f99a71a3aa285ed3cf0c6ebea64868c6bc0ab3cf549ae8264"),
            ("a!?" * 10000 + "\r" * 50 + "x" * 4000, 500, 80,
             "e782121dee381d88de3cdcd922c6a64d225de9cff766a44cdf53dbc6e4749c61"),
            ("中文\n\n" * 5000, 100, 0,
             "88b22a69d09899ea368f17dd718eca39b3b8da89a0af3abbf98cfe94725b6ad2"),
        ]
        for text, size, overlap, expected in examples:
            chunks = rag.split_text(text, size, overlap)
            self.assertEqual(hashlib.sha256(json.dumps(chunks, ensure_ascii=False).encode()).hexdigest(), expected)
