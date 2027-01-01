"""全库问答的工具权限、账号隔离、双向历史过滤和旧会话兼容。"""

import asyncio
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import agent
import auth
import bookmark_store
import db
import rag
from tests.fake_chat import FakeStream, OfflineChat

PATH = "/api/chat/library"


class LibraryChatTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(temp) / "full.sqlite"),
                                     PYTHON_DOTENV_DISABLED="1", JWT_SECRET_KEY=secrets.token_urlsafe(32)))
        import main
        self.main = main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(n, "unused")["id"] for n in ("owner", "visitor")]
        self.headers = {"Authorization": "Bearer " + auth.create_access_token(self.a, "owner")}
        self.fake = OfflineChat("值班", {"document_ids": ["ignored"]})
        self.get_chat = self.enterContext(patch.object(main, "get_deepseek_client", return_value=(self.fake, "offline")))
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.foreign = self.add(self.b, "秘密.txt", "值班 来自另一个账号")

    def add(self, uid, name, text):
        return asyncio.run(rag.ingest_document(uid, name, text.encode(), keyword_only=True))["id"]

    def post(self, message, *, path=PATH, code=200, **fields):
        result = self.client.post(path, headers=self.headers, json={"message": message, **fields})
        self.assertEqual(result.status_code, code, result.text[:300])
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        self.assertNotIn("来自另一个账号", result.text)
        if code == 200:
            self.assertTrue(result.text.endswith("data: [DONE]\n\n"), result.text[-160:])
            return [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: {")]
        return result.json()

    def test_empty_or_unavailable_scope_fails_before_charging_or_creating_session(self):
        self.assertTrue(self.client.get("/api/health").json()["library_chat"])
        self.assertEqual(self.client.post(PATH, json={"message": "test"}).status_code, 401)
        self.post("查看目录", code=409)
        self.post(" ", code=400)
        self.add(self.a, "自己.md", "资料")
        for fields in ({"document_ids": [self.foreign]}, {"document_ids": []}, {"user_id": self.b},
                       {"document_focus": {"mode": "overview"}}, {"tools": []}, {"library_only": False}):
            self.post("错误的范围", code=422, **fields)
        for key in ("library_only", "libraryOnly"):
            self.post("请勿降级为普通对话", path="/api/chat", code=422, **{key: True})
        private = db.create_session(user_id=self.b)
        self.assertEqual(self.post("问题", code=404, session_id=private["id"]),
                         self.post("问题", code=404, session_id="missing"))
        self.assertEqual(db.list_sessions(self.a), [])
        self.get_chat.assert_not_called()
        self.embed.assert_not_awaited()

    def test_beyond_manual_selection_limit_only_owner_documents_no_web_mcp_or_notes(self):
        target = self.add(self.a, "最早值班.md", "值班 早班名单")
        bookmark_store.create(self.a, target, 1, "不要传给模型的个人备注")
        for i in range(21):
            self.add(self.a, f"清单{i}.txt", f"其他内容 {i}")
        with patch.object(self.main.mcp_manager, "get_openai_schemas", side_effect=AssertionError), \
                patch.object(self.main.mcp_manager, "list_tools_info", side_effect=AssertionError), \
                patch.object(self.main.mcp_manager, "has_tool", side_effect=AssertionError):
            events = self.post("查询值班名单")
        self.embed.assert_not_awaited()
        request, follow = self.fake.requests
        self.assertEqual(request["tools"], agent.RAG_TOOLS)
        self.assertEqual(follow["tools"], agent.RAG_TOOLS)
        self.assertEqual(request["messages"][0]["content"], agent.LIBRARY_SYSTEM_PROMPT)
        sent = json.dumps(follow, ensure_ascii=False)
        for forbidden in ("秘密.txt", "来自另一个账号", "个人备注", "web_search", "fetch_webpage"):
            self.assertNotIn(forbidden, sent)
        catalog = json.loads(follow["messages"][-2]["content"])
        self.assertEqual(catalog["total"], 22)
        self.assertEqual(len(catalog["documents"]), 20)
        self.assertNotIn("最早值班.md", str(catalog))
        self.assertIn("早班名单", follow["messages"][-1]["content"])
        sources = next(e["sources"] for e in events if e.get("sources"))
        self.assertEqual([s["doc_id"] for s in sources], [target])
        self.assertTrue(events[-1]["trace"]["library_only"])
        session = events[0]["session"]["id"]
        items = db.get_messages(session, user_id=self.a)
        self.assertEqual(items[0]["document_scope"], [])
        self.assertTrue(all(m["trace"]["library_only"] for m in items))
        self.assertEqual(items[1]["trace"]["parent_message_id"], items[0]["id"])
        path = "/api/sessions/" + session + "/export"
        plain = self.client.get(path + "?format=json", headers=self.headers).json()
        self.assertNotIn("library_only", str(plain))
        plus = self.client.get(path + "?format=json&include_sources=true", headers=self.headers).json()
        self.assertTrue(plus["messages"][0]["library_only"])
        text = self.client.get(path + "?format=txt&include_sources=true", headers=self.headers).text
        self.assertIn("仅查全部资料", text)
        self.assertNotIn("个人备注", text)

    def test_ordinary_and_library_turns_do_not_inherit_each_other_across_mixed_history(self):
        doc = self.add(self.a, "班表.txt", "值班 一号")
        session = db.create_session(user_id=self.a)["id"]
        db.add_message(session, "user", "上次普通问题", user_id=self.a)
        db.add_message(session, "assistant", "普通回答", user_id=self.a)
        db.add_message(session, "user", "上次指定资料", user_id=self.a, document_scope=[{"id": doc}])
        db.add_message(session, "assistant", "限定回答", user_id=self.a)
        self.post("全库问题甲", session_id=session)
        first = self.fake.requests[0]["messages"]
        self.assertEqual([m["content"] for m in first[1:]], ["全库问题甲"])
        self.post("切回普通", path="/api/chat", session_id=session)
        second = self.fake.requests[2]
        self.assertNotIn("全库问题甲", str(second["messages"]))
        self.assertNotIn("请核对值班手册", str(second["messages"]))
        self.assertIn("上次普通问题", str(second["messages"]))
        self.assertIn("web_search", str(second["tools"]))
        self.add(self.a, "新进资料.txt", "另有值班安排")
        issue = self.post("全库问题乙", session_id=session)
        third = self.fake.requests[4]["messages"]
        self.assertEqual([m["role"] for m in third], ["system", "user", "assistant", "user"])
        self.assertEqual(third[1]["content"], "全库问题甲")
        self.assertNotIn("切回普通", str(third))
        self.assertEqual(len(next(e["sources"] for e in issue if e.get("sources"))), 2)
        self.post("仍限定", path="/api/chat", session_id=session, document_ids=[doc])
        self.assertNotIn("全库问题", str(self.fake.requests[6]["messages"]))

    def test_reject_unoffered_calls_before_execution_or_approval(self):
        self.add(self.a, "班表.txt", "值班")
        for name in ("web_search", "fetch_webpage", "not_listed"):
            calls = [
                NS(index=i, id=f"call{i}", function=NS(name=tool, arguments='{"query":"值班"}'))
                for i, tool in enumerate(["search_documents", name])
            ]
            stream = FakeStream([NS(choices=[NS(delta=NS(content=None, tool_calls=calls),
                                                  finish_reason="tool_calls")], usage=None)])
            with patch.object(self.fake, "create", return_value=stream), \
                    patch.object(agent, "execute_agent_tool") as execute, \
                    patch.object(self.main.approval_manager, "create_request") as approval:
                events = self.post("不允许外部工具")
            execute.assert_not_awaited()
            approval.assert_not_called()
            self.assertIn("error", events[-1])
            # 供应商没有给出用量时只推送错误帧，历史仍应标记本轮状态与工具范围。
            trace = db.get_messages(events[0]["session"]["id"], user_id=self.a)[-1]["trace"]
            self.assertEqual(trace["finish_status"], "failed")
            self.assertTrue(trace["library_only"])
            text, hits = asyncio.run(agent.execute_agent_tool(self.a, name, "{}", library_only=True))
            self.assertIn("仅能查询", text)
            self.assertEqual(hits, [])

    def test_out_of_order_or_missing_parent_only_keeps_answers_to_valid_library_questions(self):
        mark = {"library_only": True}
        items = [
            {"id": 1, "role": "assistant", "trace": {**mark, "parent_message_id": 0}},
            {"id": 2, "role": "user", "trace": mark},
            {"id": 3, "role": "user"},
            {"id": 4, "role": "assistant", "trace": {**mark, "parent_message_id": 3}},
            {"id": 5, "role": "assistant", "trace": {**mark, "parent_message_id": 2}},
            {"id": 6, "role": "assistant", "trace": mark},
            {"id": 7, "role": "user", "trace": mark, "document_scope": [{"id": self.foreign}]},
        ]
        self.assertEqual([r["id"] for r in agent.tool_history(items, True)], [2, 5])
        self.assertEqual([r["id"] for r in agent.tool_history(items, False)], [3])
