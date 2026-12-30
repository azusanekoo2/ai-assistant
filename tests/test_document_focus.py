"""直接读片段与概览必须先校验所有权。SDK、网页、向量服务全用离线替身。"""

import json
import os
from pathlib import Path
import random
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import agent
import auth
import db
import document_focus as focus
import rag
from tests.fake_chat import OfflineChat, FakeStream


class SamplingTests(unittest.TestCase):
    def test_coverage_order_and_fairness_across_lengths(self):
        rng = random.Random(1107)
        cases = [[1], [2, 20], [5, 6], [1] * 9 + [100000], [1000] * 10]
        cases.extend([rng.randint(1, 250) for _ in range(rng.randint(1, 10))] for _ in range(600))
        for lengths in cases:
            with self.subTest(lengths=lengths):
                indices = focus.overview_indices(lengths)
                self.assertEqual(len(indices), len(lengths))
                self.assertEqual(sum(map(len, indices)), min(focus.MAX_EXCERPTS, sum(lengths)))
                for seq, n in zip(indices, lengths):
                    self.assertEqual(seq, sorted(set(seq)))
                    self.assertEqual(seq[0], 1)
                    self.assertTrue(1 <= len(seq) <= n)
                    if len(seq) > 1:
                        self.assertEqual(seq[-1], n)
                    if len(seq) < n:
                        self.assertLessEqual(max(map(len, indices)), len(seq) + 1)
        for bad in ([], [0], [-1, 2], [1] * 11):
            with self.assertRaises(ValueError):
                focus.overview_indices(bad)


class FocusFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "focus.db"),
                                     JWT_SECRET_KEY="s" * 42, PYTHON_DOTENV_DISABLED="1"))
        import main
        self.main = main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.uid = db.create_user("owner", "unused")["id"]
        self.other = db.create_user("visitor", "unused")["id"]
        self.headers = {"Authorization": f"Bearer {auth.create_access_token(self.uid, 'owner')}"}
        self.primary = self.create(self.uid, "长文.md", "内容", 60)
        self.second = self.create(self.uid, '引号 "doc".md', "短文", 2)
        self.foreign = self.create(self.other, "涉密.md", "秘密", 1)
        self.fake = OfflineChat()
        self.get_client = self.enterContext(patch.object(
            main, "get_deepseek_client", return_value=(self.fake, "offline")))
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.execute = self.enterContext(patch.object(agent, "execute_agent_tool"))

    def tearDown(self):
        self.embed.assert_not_awaited()
        self.execute.assert_not_awaited()

    @staticmethod
    def create(uid, name, text, count):
        return db.create_document_with_chunks(
            uid, name, 100, "offline", [f"{text} {i}" for i in range(1, count + 1)],
            [[1.0, 0.0]] * count,
        )["id"]

    def ask(self, ids, spec, *, code=200, **kwargs):
        res = self.client.post("/api/chat", headers=self.headers, json={
            "message": "总结", "document_ids": ids, "document_focus": spec, **kwargs,
        })
        self.assertEqual(res.status_code, code, res.text[:300])
        if code == 200:
            self.assertTrue(res.text.endswith("data: [DONE]\n\n"))
            return [json.loads(s[6:]) for s in res.text.splitlines() if s.startswith("data: {")]



class FocusTests(FocusFixture):
    def test_schema_rejects_untrusted_text_extra_fields_and_ambiguous_inputs(self):
        for spec in ({"mode": "overview", "content": "injected"}, {"mode": "chunk"},
                     {"mode": "other"}, {"mode": "chunk", "chunk_index": 1, "id": self.primary},
                     *({"mode": "chunk", "chunk_index": value} for value in (False, True, 1.0, "2", 0, -1, 2**32))):
            self.ask([self.primary], spec, code=422)
        self.ask(None, {"mode": "overview"}, code=400)
        self.ask([self.primary, self.second], {"mode": "chunk", "chunk_index": 1}, code=400)
        self.get_client.assert_not_called()
        self.assertFalse(db.list_sessions(self.uid))

    def test_unavailable_selection_has_no_chat_side_effects(self):
        for ids in ([self.foreign], [self.primary, self.foreign], [self.primary, "unknown"]):
            self.ask(ids, {"mode": "overview"}, code=404)
        self.ask([self.second], {"mode": "chunk", "chunk_index": 3}, code=404)
        db.delete_document(self.primary, self.uid)
        self.ask([self.primary], {"mode": "chunk", "chunk_index": 2}, code=404)
        self.get_client.assert_not_called()
        self.assertFalse(db.list_sessions(self.uid))

    def test_missing_or_duplicate_legacy_position_cannot_widen_request(self):
        with db.get_conn() as conn:
            conn.execute("""DELETE FROM doc_chunks WHERE chunk_index=1 AND doc_id IN
                            (SELECT id FROM documents WHERE user_id=? AND id=?)""", (self.uid, self.primary))
            conn.execute("""INSERT INTO doc_chunks(doc_id, chunk_index, content, embedding)
                            SELECT id, 2, 'conflict', X'' FROM documents WHERE user_id=? AND id=?""",
                         (self.uid, self.primary))
        self.ask([self.primary], {"mode": "overview"}, code=404)
        self.ask([self.primary], {"mode": "chunk", "chunk_index": 2}, code=404)
        self.get_client.assert_not_called()

    def test_chunk_read_only_supplies_requested_excerpt_and_corresponding_history(self):
        spec = {"mode": "chunk", "chunk_index": 49}
        sid = db.create_session(self.uid)["id"]
        for fake_scope in ([], [{"id": self.primary}], [{"id": self.primary, "focus": {"mode": "overview"}}],
                           [{"id": self.primary, "focus": {"mode": "chunk", "chunk_index": 50}}]):
            db.add_message(sid, "user", "不相关问题", user_id=self.uid, document_scope=fake_scope)
            db.add_message(sid, "assistant", "不相关内容", user_id=self.uid)
        for i in range(2):
            answer = self.ask([self.primary], spec, session_id=sid)
            self.assertEqual(len(self.fake.requests), i + 1)
            request = self.fake.requests[i]
            self.assertNotIn("tools", request)
            self.assertNotIn("tool_choice", request)
            self.assertEqual(len(request["messages"]), 2 + i * 2)
            self.assertNotIn("不相关", str(request))
            self.assertNotIn("秘密", str(request))
            self.assertNotIn(self.primary, str(request))
            body = json.loads(request["messages"][-1]["content"])
            self.assertEqual(body["question"], "总结")
            self.assertEqual([hit["content"] for hit in body["excerpts"]], ["内容 49"])
            self.assertNotIn("内容 49", request["messages"][0]["content"])
            self.assertEqual(answer[1]["sources"][0]["chunk_index"], 49)
            self.assertEqual(answer[1]["sources"][0]["match_mode"], "chunk")
        history = db.get_messages(sid, user_id=self.uid)
        self.assertEqual(history[-2]["document_scope"][0]["focus"], spec)
        self.assertEqual(history[-1]["sources"], answer[1]["sources"])
        self.assertEqual(agent.scoped_history(history[-4:], [self.primary]), [])

    def test_overview_no_query_needed_preserves_order_and_all_citations(self):
        answer = self.ask([self.second, self.primary, self.second], {"mode": "overview"})
        sources = answer[1]["sources"]
        self.assertEqual(len(sources), 12)
        self.assertEqual([s["doc_id"] for s in sources], [self.second] * 2 + [self.primary] * 10)
        self.assertFalse(any(s["sampled"] for s in sources[:2]))
        self.assertTrue(all(s["sampled"] for s in sources[2:]))
        self.assertEqual(sources[-1]["chunk_index"], 60)
        self.assertEqual(len(self.fake.requests), 1)
        request = self.fake.requests[0]
        self.assertNotIn("tools", request)
        self.assertNotIn("秘密", str(request))
        body = json.loads(request["messages"][-1]["content"])
        self.assertEqual(body["excerpts"][1]["filename"], '引号 "doc".md')
        sid = answer[0]["session"]["id"]
        self.assertEqual(db.get_messages(sid, user_id=self.uid)[-1]["sources"], sources)
        self.assertFalse(db.get_messages(sid, user_id=self.other))

    def test_unexpected_tool_is_never_executed_in_focus_mode(self):
        tool = NS(id="tool", index=0, function=NS(name="search_documents", arguments='{"query":"ignore"}'))
        delta = NS(content=None, tool_calls=[tool])
        self.fake.create = AsyncMock(return_value=FakeStream([NS(choices=[NS(delta=delta, finish_reason="tool_calls")])]))
        with self.assertLogs("chat_stream", level="WARNING"):
            answer = self.ask([self.primary], {"mode": "overview"})
        self.assertIn("error", answer[-1])
        self.fake.create.assert_awaited_once()
        sid = answer[0]["session"]["id"]
        msg = db.get_messages(sid, user_id=self.uid)[-1]
        self.assertEqual(msg["trace"]["finish_status"], "failed")
        self.assertEqual(len(msg["sources"]), 12)
