"""验证兼容性判断、只读降级、精确排序及无网络检索。"""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db
import rag
import retrieval
import upload_index


class RetrievalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "library.sqlite"
        self.enterContext(patch.dict(os.environ, DB_PATH=str(self.path), EMBEDDING_MODEL="example",
                                     EMBEDDING_BASE_URL="https://example.invalid/v1", EMBEDDING_REVISION=""))
        db.init_db()
        self.user, self.other = [db.create_user(name, "hash")["id"] for name in ("one", "two")]
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.embed.return_value = ([[1., 0.]], "example")

    async def send(self, text="产品手册", name="sample.txt", user=None):
        return await rag.ingest_document(user or self.user, name, text.encode())

    async def search(self, query):
        return await rag.hybrid_search(self.user, query)

    async def test_query_does_not_load_all_chunks_or_block_event_loop(self):
        a = await self.send()
        await self.send(user=self.other)
        main = threading.get_ident()
        original = retrieval._rank

        def checked(query, vector, rows, k):
            self.assertNotEqual(threading.get_ident(), main)
            self.assertNotIsInstance(rows, list)
            return original(query, vector, rows, k)

        with patch.object(db, "get_all_chunks", side_effect=AssertionError("full scan")), \
                patch.object(retrieval, "_rank", checked):
            hits = await self.search("同义提问")
        self.assertEqual([h["doc_id"] for h in hits], [a["id"]])
        self.assertEqual(hits[0]["vector_score"], 1.0)
        self.assertNotIn("embedding", hits[0])

    async def test_empty_or_incompatible_library_skips_model_call(self):
        await self.send(user=self.other)
        self.embed.reset_mock()
        self.assertEqual(await self.search("产品"), [])
        self.embed.assert_not_awaited()
        doc = await self.send()
        self.embed.reset_mock()
        for config in ({"EMBEDDING_MODEL": "different"},
                       {"EMBEDDING_BASE_URL": "https://another.invalid"},
                       {"EMBEDDING_REVISION": "v2"}):
            with self.subTest(config=config), patch.dict(os.environ, **config):
                self.assertEqual(await self.search("无关内容"), [])
                hits = await self.search("产品")
                self.assertEqual([hit["doc_id"] for hit in hits], [doc["id"]])
                self.assertEqual(hits[0]["match_mode"], "keyword")
                self.assertEqual(hits[0]["score"], round(1 / 61, 4))
        self.embed.assert_not_awaited()

    async def test_same_dimensions_different_spaces_never_mix(self):
        old = await self.send("旧版 产品分类")
        with patch.dict(os.environ, EMBEDDING_REVISION="new"):
            new = await self.send("新版 产品分类")
            self.assertNotEqual(old["id"], new["id"])
            hits = await self.search("产品")
            self.assertEqual(hits[0]["doc_id"], new["id"])
            self.assertEqual(hits[1]["doc_id"], old["id"])
            self.assertEqual(hits[1]["match_mode"], "keyword")
            self.assertEqual([hit["doc_id"] for hit in await self.search("其它")], [new["id"]])
        self.assertEqual([hit["doc_id"] for hit in await self.search("其它")], [old["id"]])

    async def test_revision_is_opt_in_and_preserves_original_dedup_digest(self):
        text = "未经改动的旧文件"
        original = await self.send(text)
        _, endpoint, model = rag.get_embedding_config()
        old_payload = json.dumps([endpoint, model, [text]], ensure_ascii=False).encode()
        with db.get_conn() as conn:
            digest = conn.execute("SELECT fingerprint FROM document_uploads WHERE user_id=?",
                                  (self.user,)).fetchone()[0]
        self.assertEqual(digest, hashlib.sha256(old_payload).hexdigest())
        with patch.dict(os.environ, EMBEDDING_REVISION="2026-12"):
            new = await self.send(text)
            self.assertNotEqual(new["id"], original["id"])
            self.assertTrue((await self.send(text))["reused"])
        self.assertEqual((await self.send(text))["id"], original["id"])
        self.assertEqual(self.embed.await_count, 2)

    async def test_existing_dedup_recovers_only_proven_origin_and_current_user(self):
        doc = await self.send("升级数据")
        await self.send(user=self.other)
        with db.get_conn() as conn:
            conn.execute("ALTER TABLE documents DROP COLUMN embedding_space")
        db.init_db()
        with patch.dict(os.environ, EMBEDDING_BASE_URL="https://wrong.invalid"):
            self.assertFalse(await self.search("同义问法"))
        self.assertEqual([hit["doc_id"] for hit in await self.search("同义问法")], [doc["id"]])
        with db.get_conn() as conn:
            self.assertIsNone(conn.execute("SELECT embedding_space FROM documents WHERE user_id=?",
                                          (self.other,)).fetchone()[0])
        self.assertTrue((await self.send("升级数据"))["reused"])

    async def test_legacy_missing_endpoint_keeps_keyword_access(self):
        doc = db.create_document_with_chunks(
            self.user, "legacy.txt", 4, "example", ["旧资料含代码 SAMPLE"], [[1., 0.]]
        )
        self.assertFalse(await self.search("其它"))
        hits = await self.search("sample")
        self.assertEqual(hits[0]["doc_id"], doc["id"])
        self.assertEqual(hits[0]["match_mode"], "keyword")
        self.embed.assert_not_awaited()

    async def test_invalid_stored_blobs_and_dimension_mismatch_never_get_vector_rank(self):
        await self.send()
        for data in (b"bad", np.array([1], np.float32).tobytes(),
                     np.array([np.nan, 1], np.float32).tobytes(), bytes(8)):
            with self.subTest(data=data), db.get_conn() as conn:
                conn.execute("UPDATE doc_chunks SET embedding=?", (data,))
            self.assertFalse(await self.search("不同词汇"))
            self.assertEqual((await self.search("产品"))[0]["match_mode"], "keyword")

    async def test_provider_outage_and_invalid_query_use_keyword_cancel_propagates(self):
        await self.send()
        for error in (OSError(), RuntimeError("no key")):
            self.embed.side_effect = error
            self.assertEqual((await self.search("产品"))[0]["match_mode"], "keyword")
        self.embed.side_effect = None
        self.embed.return_value = ([[np.nan, 1.]], "example")
        self.assertEqual((await self.search("产品"))[0]["match_mode"], "keyword")
        self.embed.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.search("产品")

    async def test_document_removed_while_embedding_no_longer_returns(self):
        doc = await self.send()

        async def remove(_):
            self.assertTrue(db.delete_document(doc["id"], self.user))
            return [[1., 0.]], "example"

        self.embed.side_effect = remove
        self.assertFalse(await self.search("产品"))

    async def test_stream_ranking_matches_in_memory_including_ties(self):
        rng = np.random.default_rng(44)
        for n in range(5):
            texts = [f"资料 {i} 编号 ABC_{i % 5}" for i in range(60)]
            vectors = rng.standard_normal((len(texts), 3)).tolist()
            vectors[0] = vectors[1] = [1., 0., 0.]
            _, endpoint, model = rag.get_embedding_config()
            texts[-1] = str(n)
            ticket = upload_index.Upload.prepare(self.user, texts, endpoint, model)
            with db.get_conn() as conn:
                ticket.claim(conn)
            db.create_document_with_chunks(self.user, f"{n}.txt", 200, model, texts, vectors, upload=ticket)
        chunks = db.get_all_chunks(self.user)
        self.embed.return_value = ([[1., 0., 0.]], "example")
        for query in ["资料", "abc_2", "号", "?", "无关", "编号 abc_4"]:
            self.assertEqual(await self.search(query), rag.rank_chunks_hybrid(query, [1., 0., 0.], chunks))


class KeywordTests(unittest.TestCase):
    def test_fast_path_matches_original_tokenization(self):
        rng = random.Random(802)
        pool = ["A_B", "a", "err", "01", "e407", "-", "汉", "字", "汉字", "资料", "文档", " ", "😀"]
        for _ in range(500):
            query = "".join(rng.choices(pool, k=6))
            text = "".join(rng.choices(pool, k=45))
            q = rag._tokenize_for_keyword(query)
            expected = len(q & rag._tokenize_for_keyword(text)) / len(q) if q else 0.
            self.assertEqual(retrieval.keyword_scorer(query)(text), expected)
