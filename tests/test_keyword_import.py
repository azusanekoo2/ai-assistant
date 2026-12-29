"""不用任何模型密钥也可以建立可搜索的个人资料库，关键词资料绝不隐式向量化。"""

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


class KeywordTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "keyword.db"),
                                     JWT_SECRET_KEY="x" * 48, EMBEDDING_API_KEY="", DEEPSEEK_API_KEY="",
                                     EMBEDDING_MODEL="sample", PYTHON_DOTENV_DISABLED="1"))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(name, "unused")["id"] for name in ("alice", "bob")]
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.embed.return_value = ([[1., 0.]], "sample")
        self.raw = "门店报修编号 FIX900，请联系设备组。".encode()

    def req(self, method, path="", owner="a", **options):
        user = self.a if owner == "a" else self.b
        headers = {"Authorization": f"Bearer {auth.create_access_token(user, 'test')}"} if owner else {}
        return self.client.request(method, "/api/documents" + path, headers=headers, **options)

    def upload(self, owner="a", raw=None, name="local.txt", path="/keyword"):
        return self.req("POST", path, owner, files={"file": (name, self.raw if raw is None else raw)})

    def probe(self, owner="a", path="/keyword/preflight"):
        return self.req("POST", path, owner, json={
            "size": len(self.raw), "kind": "text", "sha256": hashlib.sha256(self.raw).hexdigest(),
        }).json()

    def search(self, user, ids=None):
        return asyncio.run(rag.hybrid_search(user, "报修 FIX900", document_ids=ids))

    def test_without_keys_index_paginate_and_query(self):
        self.assertTrue(self.client.get("/api/health").json()["keyword_import"])
        result = self.upload()
        self.assertEqual(result.status_code, 200, result.text)
        doc = result.json()
        self.assertFalse(doc["reused"])
        self.assertEqual(doc["index_mode"], "keyword")
        self.assertFalse(doc["embedding_model"])
        db.init_db()
        self.assertEqual(self.req("GET").json()["documents"][0]["index_mode"], "keyword")
        self.assertEqual(db.get_all_chunks(self.a)[0]["embedding"], b"")
        detail = self.req("GET", f"/{doc['id']}/chunks").json()
        self.assertFalse(detail["document"]["index_compatible"])
        self.assertEqual(detail["chunks"][0]["content"], self.raw.decode())
        self.assertEqual(self.req("GET", "/search?q=fix900").json()["documents"][0]["id"], doc["id"])
        hits = self.search(self.a)
        self.assertEqual([h["doc_id"] for h in hits], [doc["id"]])
        self.assertEqual(hits[0]["match_mode"], "keyword")
        self.assertEqual(self.search(self.b), [])
        self.assertEqual(self.search(self.b, [doc["id"]]), [])
        self.embed.assert_not_awaited()

    def test_keyword_dedup_is_local_user_and_model_independent(self):
        self.assertEqual(self.upload(owner=None).status_code, 401)
        self.assertEqual(self.req("POST", "/keyword/preflight", None, json={}).status_code, 401)
        doc = self.upload().json()
        with patch.dict(os.environ, EMBEDDING_API_KEY="configured", EMBEDDING_MODEL="new",
                        EMBEDDING_REVISION="v3", EMBEDDING_BASE_URL="https://example.invalid"):
            self.assertEqual(self.probe()["document"], dict(doc, reused=True))
            self.assertEqual(self.probe("b"), {"status": "missing"})
            self.assertEqual(self.probe(path="/preflight"), {"status": "missing"})
            self.assertEqual(self.upload(raw=self.raw + b"\r\n", name="copy.md").json(), dict(doc, reused=True))
            other = self.upload("b").json()
            self.assertNotEqual(other["id"], doc["id"])
            self.assertEqual(self.upload(raw=b"different").json()["reused"], False)
            self.assertEqual(self.req("DELETE", "/" + doc["id"], "b").status_code, 404)
            self.assertEqual(self.req("DELETE", "/" + doc["id"]).status_code, 200)
            self.assertEqual(self.probe(), {"status": "missing"})
            self.assertEqual(self.probe("b")["document"]["id"], other["id"])
        self.embed.assert_not_awaited()

    def test_explicit_modes_do_not_mix_or_invoke_model_for_keyword_scope(self):
        with patch.dict(os.environ, EMBEDDING_API_KEY="configured"):
            saved = self.upload(path="").json()
            self.assertEqual(saved["index_mode"], "hybrid")
            self.embed.assert_awaited_once()
            self.embed.reset_mock()
            self.assertEqual(self.probe(), {"status": "missing"})
            local = self.upload().json()
            self.assertNotEqual(saved["id"], local["id"])
            self.assertEqual([h["doc_id"] for h in self.search(self.a, [local["id"]])], [local["id"]])
            self.assertEqual(self.upload().json()["id"], local["id"])
            self.embed.assert_not_awaited()
            hits = self.search(self.a)
            self.assertEqual([h["doc_id"] for h in hits], [saved["id"], local["id"]])
            self.assertEqual(hits[1]["match_mode"], "keyword")
            self.embed.assert_awaited_once()

    def test_many_concurrent_keyword_imports_publish_once(self):
        async def run():
            return await asyncio.gather(*(
                rag.ingest_document(self.a, f"copy-{n}.txt", self.raw * 530, keyword_only=True)
                for n in range(8)
            ))

        results = asyncio.run(run())
        self.assertEqual(len({r["id"] for r in results}), 1)
        self.assertEqual(sum(r["reused"] for r in results), 7)
        self.assertEqual(len(db.list_documents(self.a)), 1)
        self.embed.assert_not_awaited()
