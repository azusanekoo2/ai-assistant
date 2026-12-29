"""验证 OpenAI 兼容端点的切片顺序、维度、资源释放和原子回滚。"""

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db
import rag
from vector_data import InvalidEmbedding


def response(*pairs):
    return SimpleNamespace(data=[SimpleNamespace(index=i, embedding=v) for i, v in pairs])


class BatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, EMBEDDING_API_KEY="offline",
                                     DB_PATH=str(Path(tmp.name) / "test.db")))
        db.init_db()
        self.uid = db.create_user("test", "unused")["id"]
        self.enterContext(patch.object(rag, "EMBED_BATCH_SIZE", 2))
        self.client = self.enterContext(patch.object(rag, "AsyncOpenAI")).return_value
        self.create = AsyncMock()
        self.client.__aenter__.return_value.embeddings.create = self.create

    async def test_reorders_indexed_then_preserves_unindexed_batch_and_closes_client(self):
        self.create.side_effect = [
            response((1, [2., 3.]), (0, [1., 0.])),
            response((None, [4., 0.]), (None, [5., 0.])),
        ]
        vectors, _ = await rag.embed_texts(["a", "b", "c", "d"])
        self.assertEqual([v[0] for v in vectors], [1., 2., 4., 5.])
        self.assertTrue(all(v.dtype == np.float32 for v in vectors))
        self.assertEqual(self.create.await_count, 2)
        self.client.__aexit__.assert_awaited_once()

    async def test_rejects_malformed_outputs(self):
        for bad in (
            response((0, [1.])), response((0, [1.]), (0, [2.])),
            response((1, [1.]), (2, [2.])), response((None, [1.]), (0, [2.])),
            response((0, [1.]), (1, [float("inf")])), response((0, []), (1, [1.])),
            response((0, [0.]), (1, [1.])), response((0, [[1.]]), (1, [2.])),
            response((0, [1.]), (1, [1., 2.])),
        ):
            with self.subTest(bad=bad):
                self.create.return_value = bad
                with self.assertRaises(InvalidEmbedding):
                    await rag.embed_texts(["a", "b"])

    async def test_bad_later_batch_releases_claim_and_retries_without_partial_writes(self):
        payload = b"a" * 1000
        self.create.side_effect = [
            response((0, [1.]), (1, [1.])), response((0, [1., 2.])),
            response((0, [1.]), (1, [1.])), response((0, [1.])),
        ]
        with self.assertRaises(InvalidEmbedding):
            await rag.ingest_document(self.uid, "a.txt", payload)
        self.assertFalse(db.list_documents(self.uid))
        self.assertFalse(db.get_all_chunks(self.uid))
        with db.get_conn() as conn:
            n = conn.execute("SELECT count(*) FROM document_uploads WHERE user_id=?", (self.uid,)).fetchone()[0]
            self.assertEqual(n, 0)
        self.assertFalse((await rag.ingest_document(self.uid, "a.txt", payload))["reused"])
        self.assertEqual(len(db.get_all_chunks(self.uid)), 3)
