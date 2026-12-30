"""不生成回答的资料片段检索。范围、费用控制、排序和降级均使用临时库。"""

import asyncio
import os
from pathlib import Path
import secrets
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


class PassageSearchTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "DB_PATH": str(Path(folder) / "library.sqlite"),
            "JWT_SECRET_KEY": secrets.token_urlsafe(32),
            "EMBEDDING_API_KEY": "offline", "EMBEDDING_MODEL": "offline",
            "EMBEDDING_BASE_URL": "https://example.invalid/", "EMBEDDING_REVISION": "",
            "PYTHON_DOTENV_DISABLED": "1",
        }))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(name, "fake")["id"] for name in ("owner", "other")]
        self.embed = self.enterContext(patch.object(rag, "embed_texts", return_value=([[1., 0.]], "offline")))
        self.enterContext(patch.object(main, "get_deepseek_client", side_effect=AssertionError("unexpected chat")))
        self.doc = self.add(self.a, "运营.md", ["编号 ERR-E407 处理 配置异常", "重置路由", "归档密钥"], semantic=True)
        self.other = self.add(self.b, "private.txt", ["ERR-E407 配置异常 对方私密信息"], semantic=True)
        self.keywords = self.add(self.a, "本地.txt", ["配置检查", "ERR-E407 需要重试"])

    @staticmethod
    def add(user, name, chunks, *, semantic=False):
        _, endpoint, model = rag.get_embedding_config()
        ticket = upload_index.Upload.prepare(user, chunks, endpoint, model, keyword_only=not semantic)
        with db.get_conn() as conn:
            ticket.claim(conn)
        vectors = [[1., 0.]] * len(chunks) if semantic else None
        return db.create_document_with_chunks(
            user, name, 120, model if semantic else "", chunks, vectors, upload=ticket,
        )["id"]

    def request(self, query="err-e407 配置", *, owner=True, **kwargs):
        headers = {"Authorization": "Bearer " + auth.create_access_token(self.a, "owner")} if owner else {}
        return self.client.post("/api/documents/retrieve", headers=headers, json={"query": query, **kwargs})

    def test_local_non_contiguous_match_keeps_literal_search_and_chat_history_unchanged(self):
        with patch.object(rag.document_store, "has_vectors", side_effect=AssertionError("vector check")):
            response = self.request()
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(response.json()["semantic"], "not_requested")
            self.assertEqual(self.request("unrelated").json()["hits"], [])
        hits = response.json()["hits"]
        self.assertEqual([h["doc_id"] for h in hits], [self.doc, self.keywords, self.keywords])
        self.assertEqual([h["chunk_index"] for h in hits], [1, 2, 1])
        self.assertEqual(hits[0]["content"], "编号 ERR-E407 处理 配置异常")
        self.assertEqual(set(hits[0]["matched_terms"]), {"err", "e407", "配置"})
        self.assertTrue(all(h["match_mode"] == "keyword" for h in hits))
        self.assertEqual(set(hits[0]), {"doc_id", "chunk_index", "filename", "content", "match_mode", "matched_terms"})
        self.assertNotIn("私密", response.text)
        self.assertEqual(db.list_sessions(self.a), [])
        self.assertEqual(rag.document_store.search_documents(self.a, "err-e407 配置")["documents"], [])
        self.embed.assert_not_awaited()

    def test_invalid_selection_or_missing_auth_never_reaches_vector_model(self):
        self.assertEqual(self.request(owner=False, use_semantic=True).status_code, 401)
        missing = self.request(document_ids=["absent"], use_semantic=True)
        self.assertEqual(missing.status_code, 404)
        for ids in ([self.other], [self.doc, self.other], [self.doc, "absent"]):
            result = self.request(document_ids=ids, use_semantic=True)
            self.assertEqual(result.status_code, 404)
            self.assertEqual(result.json(), missing.json())
        for fields in ({"document_ids": []}, {"document_ids": [self.doc] * 11}, {"document_ids": [" "]},
                       {"query": " "}, {"query": "x" * 241}, {"limit": 13}, {"limit": 0}, {"limit": True},
                       {"use_semantic": "false"}, {"use_semantic": 1}, {"user_id": self.b}, {"document_id": self.doc}):
            with self.subTest(fields=fields):
                self.assertEqual(self.request(**fields).status_code, 422)
        self.embed.assert_not_awaited()

    def test_semantic_opt_in_only_queries_once_and_preserves_original_rag_order(self):
        query = "配置 处理"
        args = {"document_ids": [self.doc, self.keywords, self.doc], "use_semantic": True}
        result = self.request(query, **args).json()
        self.embed.assert_awaited_once_with([query])
        self.assertEqual(result["semantic"], "ready")
        self.assertEqual({h["match_mode"] for h in result["hits"]}, {"keyword", "hybrid", "semantic"})
        original = asyncio.run(rag.hybrid_search(self.a, query, 8, document_ids=[self.doc, self.keywords]))
        def locations(hits):
            return [(hit["doc_id"], hit["chunk_index"], hit["content"]) for hit in hits]

        self.assertEqual(locations(original), locations(result["hits"]))
        self.assertEqual([h["doc_id"] for h in self.request(document_ids=[self.keywords], limit=1).json()["hits"]],
                         [self.keywords])
        self.assertEqual(db.list_sessions(self.a), [])

    def test_no_compatible_or_keyword_only_docs_do_not_trigger_query(self):
        result = self.request(document_ids=[self.keywords], use_semantic=True)
        self.assertEqual(result.json()["semantic"], "no_compatible_index")
        self.assertEqual({h["doc_id"] for h in result.json()["hits"]}, {self.keywords})
        with patch.dict(os.environ, EMBEDDING_REVISION="changed"):
            self.assertEqual(self.request(use_semantic=True).json()["semantic"], "no_compatible_index")
        self.embed.assert_not_awaited()

    def test_provider_errors_and_wrong_model_return_keywords_without_provider_details(self):
        local = self.request().json()["hits"]
        for err, state in ((rag.EmbeddingNotConfigured(), "not_configured"),
                           (OSError("do not disclose"), "unavailable"),
                           (None, "unavailable")):
            self.embed.side_effect = err
            self.embed.return_value = ([[1., 0.]], "wrong model")
            result = self.request(use_semantic=True)
            self.assertEqual(result.json(), {"hits": local, "semantic": state})
            self.assertNotIn("disclose", result.text)

    def test_delete_while_awaiting_provider_does_not_return_stale_or_unselected_docs(self):
        async def delete(_):
            self.assertTrue(db.delete_document(self.doc, self.a))
            return [[1., 0.]], "offline"

        self.embed.side_effect = delete
        self.assertEqual(self.request(document_ids=[self.doc], use_semantic=True).json()["hits"], [])
        self.embed.assert_awaited_once()

    def test_bounded_results_never_include_extra_content_from_the_other_account(self):
        extra = self.add(self.a, "长文.md", [f"编号 {i}" for i in range(60)])
        results = self.request("编号", document_ids=[extra]).json()["hits"]
        self.assertEqual([h["chunk_index"] for h in results], list(range(1, 9)))
        self.assertEqual(len(self.request("编号", limit=12).json()["hits"]), 12)
        self.embed.assert_not_awaited()
