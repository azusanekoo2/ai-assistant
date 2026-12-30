"""资料浏览、重命名、限定提问与引用快照全链路，包含跨账号负向用例。"""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import agent
import auth
import db
import rag
from tests.fake_chat import OfflineChat


class DocumentLibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "library.db"),
                                     JWT_SECRET_KEY="s" * 40, EMBEDDING_MODEL="offline"))
        import main
        self.main = main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.users = {n: db.create_user(n, "unused")["id"] for n in ("alice", "bob")}
        self.a, self.b = self.users.values()
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.embed.side_effect = self.vectors
        self.primary = self.upload("Manual.md", "值班长 电话 80%_A\n\n" + "甲" * 1400 + "\n\n值班长 接班")
        self.second = self.upload("新资料.txt", "不在范围的值班记录")
        self.foreign = self.upload("别人的手册.txt", "第三方私密值班记录", "bob")
        self.embed.reset_mock()

    @staticmethod
    async def vectors(chunks):
        return [[1., 1.] for _ in chunks], "offline"

    def request(self, method, path, account="alice", **kwargs):
        headers = {}
        if account:
            token = auth.create_access_token(self.users[account], account)
            headers = {"Authorization": f"Bearer {token}"}
        return self.client.request(method, "/api/" + path, headers=headers, **kwargs)

    def upload(self, name, text, account="alice"):
        result = self.request("POST", "documents", account, files={"file": (name, text.encode())})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def search(self, q, **options):
        result = self.request("GET", "documents/search", params=dict(q=q, **options))
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_literal_lookup_excerpt_paging_and_ownership(self):
        self.assertEqual(self.search("第三方")["documents"], [])
        self.assertEqual(self.search("别人的")["documents"], [])
        expected = self.primary["id"]
        for term in ("MANUAL", "%", "_", "80%_a", "值班长"):
            self.assertEqual([d["id"] for d in self.search(term)["documents"]], [expected])
        self.assertEqual(self.search("值班长")["documents"][0]["chunk_index"], 1)
        snippet = self.search("80%_")["documents"][0]["excerpt"]
        self.assertIn("80%_A", snippet)
        self.assertLess(len(snippet), 120)
        page1 = self.search("值班", limit=1)
        self.assertTrue(page1["has_more"])
        page2 = self.search("值班", limit=1, offset=1)
        self.assertFalse(page2["has_more"])
        self.assertNotEqual(page1["documents"][0]["id"], page2["documents"][0]["id"])
        self.embed.assert_not_awaited()

    def test_paginated_reader_preserves_indices_never_exposes_vectors(self):
        url = f"documents/{self.primary['id']}/chunks"
        first = self.request("GET", url, params={"size": 2}).json()
        self.assertEqual(first["total"], self.primary["chunk_count"])
        self.assertTrue(first["document"]["index_compatible"])
        self.assertEqual([c["chunk_index"] for c in first["chunks"]], [1, 2])
        self.assertEqual(set(first["chunks"][0]), {"chunk_index", "content"})
        match = self.request("GET", url, params={"q": "接班"}).json()
        self.assertEqual(match["total"], 1)
        self.assertEqual(match["chunks"][0]["chunk_index"], first["total"])
        self.assertNotIn("embedding_space", match["document"])
        self.assertNotIn("fingerprint", str(match))
        with patch.dict(os.environ, EMBEDDING_REVISION="changed"):
            self.assertFalse(self.request("GET", url).json()["document"]["index_compatible"])
        self.assertEqual(self.request("GET", url + "?page=100").json()["chunks"], [])
        for query in ("size=21", "page=0", "q=" + "x" * 121):
            self.assertEqual(self.request("GET", url + "?" + query).status_code, 422)
        self.embed.assert_not_awaited()

    def test_read_rename_delete_are_private_and_unknown_has_same_result(self):
        self.assertEqual(self.request("GET", "documents/search?q=a", None).status_code, 401)
        for method, suffix, data in (("GET", "/chunks", {}), ("PATCH", "", {"filename": "test.md"}),
                                     ("DELETE", "", {})):
            path = "documents/" + self.primary["id"] + suffix
            self.assertEqual(self.request(method, path, None, json=data).status_code, 401)
            foreign = self.request(method, path, "bob", json=data)
            self.assertEqual(foreign.status_code, 404)
            self.assertEqual(foreign.json(), self.request(method, "documents/missing" + suffix, "bob", json=data).json())
        self.assertEqual(len(db.list_documents(self.a)), 2)

    def test_rename_keeps_fingerprint_and_validates_display_name(self):
        path = "documents/" + self.second["id"]
        for filename in ("   ", "../file.txt", "dir\\x.txt", "x\ny.txt", "abc.md", ".txt"):
            with self.subTest(filename=filename):
                result = self.request("PATCH", path, json={"filename": filename})
                self.assertEqual(result.status_code, 400)
        renamed = self.request("PATCH", path, json={"filename": "  新版.txt  "}).json()
        self.assertEqual(renamed["filename"], "新版.txt")
        reused = self.upload("alternate.md", "不在范围的值班记录")
        self.assertEqual(reused["id"], self.second["id"])
        self.assertTrue(reused["reused"])
        self.assertEqual(reused["filename"], "新版.txt")
        self.embed.assert_not_awaited()

    def test_chat_invalid_scope_does_not_write_or_initialize_client(self):
        with patch.object(self.main, "get_deepseek_client") as factory:
            for ids, code in (([], 422), ([""], 422), (["abc"] * 11, 422),
                              (["unknown"], 404), ([self.primary["id"], self.foreign["id"]], 404)):
                result = self.request("POST", "chat", json={"message": "值班", "document_ids": ids})
                self.assertEqual(result.status_code, code, result.text)
            self.assertEqual(db.list_sessions(self.a), [])
            factory.assert_not_called()
        self.embed.assert_not_awaited()

    def test_scoped_chat_never_widens_and_preserves_citation_snapshots(self):
        sess = db.create_session(self.a)["id"]
        db.add_message(sess, "user", "历史未限定问题", user_id=self.a)
        db.add_message(sess, "assistant", "历史未限定答案", user_id=self.a)
        fake = OfflineChat(override={"user_id": self.b, "document_ids": [self.foreign["id"]]})
        selected = self.primary["id"]
        with patch.object(self.main, "get_deepseek_client", return_value=(fake, "offline")):
            result = self.request("POST", "chat", json={
                "message": "值班", "session_id": sess, "document_ids": [selected, selected],
            })
        self.assertEqual(result.status_code, 200)
        self.assertIn("data: [DONE]", result.text)
        events = [json.loads(line[6:]) for line in result.text.splitlines()
                  if line.startswith("data: {")]
        hits = [hit for event in events for hit in event.get("sources", [])]
        self.assertEqual({hit["doc_id"] for hit in hits}, {selected})
        self.assertEqual({t["function"]["name"] for t in fake.requests[0]["tools"]},
                         {"list_documents", "search_documents"})
        context = str(fake.requests[-1]["messages"])
        for private in ("历史未限定", "第三方私密", "别人的手册", "不在范围", "新资料"):
            self.assertNotIn(private, context)
        self.assertIn("Manual.md", context)
        self.assertEqual(db.get_user_usage(self.a)["total_tokens"], 30)
        self.assertEqual(db.get_user_usage(self.b)["total_tokens"], 0)
        self.request("PATCH", f"documents/{selected}", json={"filename": "改名.md"})
        self.request("DELETE", f"documents/{selected}")
        messages = self.request("GET", f"sessions/{sess}/messages").json()["messages"]
        self.assertEqual(messages[-2]["document_scope"], [{"id": selected, "filename": "Manual.md"}])
        self.assertEqual(messages[-1]["sources"][0]["filename"], "Manual.md")
        self.assertEqual(self.request("GET", f"documents/{selected}/chunks").status_code, 404)

    def test_scoped_tools_do_not_invoke_external_services(self):
        with patch.object(agent.web_tools, "web_search") as search:
            _, sources = asyncio.run(agent.execute_agent_tool(
                self.a, "web_search", '{"query":"private"}', document_ids=[self.primary["id"]]
            ))
            self.assertEqual(sources, [])
            search.assert_not_called()
        for ids in ([], [self.foreign["id"]]):
            self.assertEqual(asyncio.run(rag.hybrid_search(self.a, "值班", document_ids=ids)), [])
        self.embed.assert_not_awaited()

    def test_wrong_user_cannot_read_or_append_messages(self):
        sess = db.create_session(self.a)["id"]
        db.add_message(sess, "user", "私人问题", user_id=self.a)
        self.assertIsNone(db.add_message(sess, "user", "错误用户", user_id=self.b))
        self.assertEqual(db.get_messages(sess, user_id=self.b), [])
        self.assertEqual(len(db.get_messages(sess, user_id=self.a)), 1)
        self.assertTrue(db.delete_session(sess, self.a))
        self.assertIsNone(db.add_message(sess, "assistant", "迟到回复", user_id=self.a))
        self.assertEqual(db.get_messages(sess, user_id=self.a), [])

    def test_search_bodies_preserve_literal_results_and_never_accept_an_owner(self):
        keyword = "80%_A"
        for endpoint, options in (
            ("documents/search", {"limit": 1, "offset": 0}),
            ("documents/" + self.primary["id"] + "/chunks", {"page": 1, "size": 1}),
        ):
            body = {"query": keyword, **options}
            expected = self.request("GET", endpoint, params={"q": keyword, **options})
            reply = self.request("POST", endpoint, json=body)
            self.assertEqual(expected.status_code, 200)
            self.assertEqual(expected.json(), reply.json())
            self.assertEqual(reply.headers["cache-control"], "no-store")
            self.assertEqual(reply.headers["x-content-type-options"], "nosniff")
            self.assertNotIn("第三方私密", reply.text)
            self.assertEqual(self.request("POST", endpoint, None, json=body).status_code, 401)
            other = self.request("POST", endpoint, "bob", json=body)
            if endpoint.endswith("/chunks"):
                self.assertEqual(other.status_code, 404)
            else:
                self.assertEqual(other.json()["documents"], [])
            invalid = self.request("POST", endpoint, "bob", json={**body, "user_id": self.a})
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn(self.a, invalid.text)
        self.embed.assert_not_awaited()

    def test_private_response_headers_and_validation_redaction_even_on_failure(self):
        secret = "sensitive-value"
        for endpoint, fields in [
            ("documents/search", {"query": secret * 10}),
            ("documents/search", {"query": secret, "offset": -1}),
            ("documents/search", {"query": secret, "limit": True}),
            ("documents/" + self.primary["id"] + "/chunks", {"query": secret, "size": 21}),
            ("documents/retrieve", {"query": "", secret: "extra"}),
            ("chat", {"message": {"inner": secret}}),
        ]:
            error = self.request("POST", endpoint, json=fields)
            self.assertEqual(error.status_code, 422)
            self.assertNotIn(secret, error.text)
            self.assertNotIn('"input":', error.text)
            self.assertEqual(error.headers["cache-control"], "no-store")
        for endpoint, account, expected in [
            ("auth/me", None, 401), ("auth/me", "alice", 200),
            ("sessions", "bob", 200), ("documents/wrong/chunks", "alice", 404),
        ]:
            answer = self.request("GET", endpoint, account)
            self.assertEqual(answer.status_code, expected)
            self.assertEqual(answer.headers["cache-control"], "no-store")
        self.embed.assert_not_awaited()
