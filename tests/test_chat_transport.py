"""SSE 资源释放、错误脱敏、中途停止与跨标签页资料范围。"""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import agent
from approval import ApprovalManager
import chat_stream
from chat_transport import ChatResponse, keepalive
import db
from tests.fake_chat import FakeStream


def event(text="", tool=None):
    delta = NS(content=text, tool_calls=[tool] if tool else None)
    return NS(choices=[NS(delta=delta)], usage=None)


def tool_call():
    return NS(index=0, id="call_1", function=NS(name="mcp_local__test", arguments='{"value":"abc"}'))


class TransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "chat.db"),
                                     PYTHON_DOTENV_DISABLED="1"))
        db.init_db()
        self.a = db.create_user("owner", "unused")["id"]
        self.session = db.create_session(self.a)
        self.sid = self.session["id"]
        self.parent = db.add_message(self.sid, "user", "request", user_id=self.a)
        self.stream = FakeStream([event("answer")])
        self.stream.close = AsyncMock()
        self.create = AsyncMock(return_value=self.stream)
        self.client = NS(chat=NS(completions=NS(create=self.create)), close=AsyncMock())
        self.approvals = ApprovalManager(5)
        self.mcp = NS(list_tools_info=lambda: [], get_openai_schemas=lambda: [],
                      has_tool=lambda name: True, call_tool=AsyncMock(return_value="ok"))

    def events(self):
        return chat_stream.generate_chat_sse(
            client=self.client, model="local", mode="fast", user_id=self.a, session_id=self.sid,
            updated_session=self.session, llm_messages=[{"role": "user", "content": "request"}],
            active_tools=[], approvals=self.approvals, mcp=self.mcp, parent_message_id=self.parent["id"],
        )

    def replies(self):
        return db.get_messages(self.sid, user_id=self.a)[1:]

    async def collect(self):
        events = []

        async def send(message):
            data = message.get("body", b"").decode()
            if data.startswith("data: ") and "[DONE]" not in data:
                events.append(json.loads(data[6:]))

        await ChatResponse(self.events(), self.client).stream_response(send)
        self.client.close.assert_awaited_once()
        return events

    async def test_success_closes_once_and_retains_actual_parent(self):
        events = await self.collect()
        self.stream.close.assert_awaited_once()
        self.assertEqual([entry["content"] for entry in events if "content" in entry], ["answer"])
        reply, = self.replies()
        self.assertEqual(reply["trace"]["parent_message_id"], self.parent["id"])
        self.assertNotIn("finish_status", reply["trace"])

    async def test_client_disconnect_during_send_keeps_only_partial_reply(self):
        self.stream.events = [event("part"), event("never sent")]

        async def send(message):
            if b'"content"' in message.get("body", b""):
                raise OSError("disconnected")

        with self.assertRaises(OSError):
            await ChatResponse(self.events(), self.client).stream_response(send)
        reply, = self.replies()
        self.assertEqual(reply["content"], "part")
        self.assertEqual(reply["trace"]["finish_status"], "stopped")
        self.client.close.assert_awaited_once()
        self.stream.close.assert_awaited_once()

    async def test_setup_error_closes_client_even_before_first_frame(self):
        send = AsyncMock(side_effect=OSError())
        with self.assertRaises(OSError):
            await ChatResponse(self.events(), self.client).stream_response(send)
        self.create.assert_not_awaited()
        self.client.close.assert_awaited_once()

    async def test_error_is_classified_and_never_echoes_service_detail(self):
        self.create.side_effect = TimeoutError("secret-key and private request")
        with self.assertLogs("chat_stream") as logs:
            events = await self.collect()
        self.assertIn("超时", events[-1]["error"])
        reply, = self.replies()
        self.assertEqual(reply["trace"]["finish_status"], "failed")
        self.assertNotIn("secret-key", str([reply, events, logs.output]))

    async def test_tool_failure_not_sent_to_model_or_trace_and_no_hidden_approval_tail(self):
        tc = tool_call()
        tc.function.arguments = json.dumps({"value": "x" * 1500 + "VISIBLE_END"})
        self.stream.events = [event(tool=tc)]
        self.create.side_effect = [self.stream, FakeStream([event("no result")])]
        self.mcp.call_tool.side_effect = RuntimeError("private-server-output")
        items = []
        with self.assertLogs("chat_stream"):
            async for raw in self.events():
                items.append(raw)
                if "approval_request" in raw:
                    item = json.loads(raw[6:])["approval_request"]
                    self.assertIn("VISIBLE_END", item["args_preview"])
                    self.approvals.resolve(approval_id=item["approval_id"], user_id=self.a, approved=True)
        self.assertNotIn("private-server-output", str([items, self.replies(), self.create.await_args_list]))
        self.assertEqual(self.replies()[0]["trace"]["steps"][1]["status"], "error")
        self.assertFalse(self.approvals._pending)

    async def test_disconnect_while_approval_pending_cancels_without_execution(self):
        self.stream.events = [event(tool=tool_call())]
        ready = asyncio.Event()

        async def send(message):
            if b"approval_request" in message.get("body", b""):
                ready.set()

        task = asyncio.create_task(ChatResponse(self.events(), self.client).stream_response(send))
        await asyncio.wait_for(ready.wait(), 3)
        self.assertTrue(self.approvals._pending)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.approvals._pending)
        self.mcp.call_tool.assert_not_awaited()
        self.client.close.assert_awaited_once()
        self.assertEqual(self.replies()[0]["trace"]["finish_status"], "stopped")

    async def test_idle_comments_and_cancellation_do_not_leave_upstream_tasks(self):
        closed = asyncio.Event()

        async def source():
            try:
                yield "start"
                await asyncio.Event().wait()
            finally:
                closed.set()

        frames = keepalive(source(), seconds=.01)
        self.assertEqual(await anext(frames), "start")
        self.assertEqual(await anext(frames), ": keep-alive\n\n")
        await frames.aclose()
        self.assertTrue(closed.is_set())

    async def test_approval_expiry_starts_at_creation_and_cancel_wakes_waiter(self):
        args = {"user_id": self.a, "tool_name": "mcp", "args_preview": "{}"}
        expired, _ = self.approvals.create_request(**args)
        expired.created_at -= 10
        with self.assertRaises(KeyError):
            self.approvals.resolve(approval_id=expired.approval_id, user_id=self.a, approved=True)
        ok, reason = await asyncio.wait_for(self.approvals.wait_for_decision(expired), 1)
        self.assertFalse(ok)
        self.assertIn("超时", reason)
        pending, _ = self.approvals.create_request(**args)
        waiter = asyncio.create_task(self.approvals.wait_for_decision(pending))
        self.approvals.cancel(pending.approval_id)
        self.assertEqual(await asyncio.wait_for(waiter, 1), (False, "审批已取消"))

    def test_overlapping_answers_remain_bound_to_their_own_selection(self):
        first, second = [
            db.add_message(self.sid, "user", value, document_scope=[{"id": value}], user_id=self.a)
            for value in ("one", "two")
        ]
        for parent in (second, first):
            db.add_message(self.sid, "assistant", parent["content"] + " answer", user_id=self.a,
                           trace={"parent_message_id": parent["id"]})
        history = db.get_messages(self.sid, user_id=self.a)
        for doc_id in ("one", "two"):
            scoped = agent.scoped_history(history, [doc_id])
            self.assertEqual([m["content"] for m in scoped], [doc_id, doc_id + " answer"])
        self.assertEqual(agent.scoped_history(history[-3:], ["one"]), [])
        early = db.get_messages(self.sid, user_id=self.a, limit=20, before_id=first["id"] + 1)
        self.assertEqual(early[-1]["content"], "one")
