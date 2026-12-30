"""专项 D 零网络单元测试：MCP 异步桥接、网页审批防越权 IDOR、Trace 计费与 SSE 全链路。"""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from approval import ApprovalManager
import chat_stream
import db
from mcp_bridge import WebMCPManager
from trace_util import TurnTracer, estimate_cost_cny


class TestApprovalManager(unittest.TestCase):
    def test_approve_deny_idor_and_timeout(self):
        async def _run():
            mgr = ApprovalManager(default_timeout_sec=5.0)

            # 1. 正常批准 + 跨用户越权拦截 (IDOR)
            item, payload = mgr.create_request(
                user_id="user_a", tool_name="mcp_toolkit__eval_math", args_preview='{"expression":"1+1"}'
            )
            self.assertEqual(payload["tool_name"], "mcp_toolkit__eval_math")

            with self.assertRaises(PermissionError):
                mgr.resolve(approval_id=item.approval_id, user_id="user_b", approved=True)

            waiter = asyncio.create_task(mgr.wait_for_decision(item))
            await asyncio.sleep(0.02)
            mgr.resolve(approval_id=item.approval_id, user_id="user_a", approved=True)
            ok, _ = await waiter
            self.assertTrue(ok)

            # 2. 用户拒绝
            item2, _ = mgr.create_request(user_id="user_a", tool_name="mcp_toolkit__text_stats", args_preview="{}")
            waiter2 = asyncio.create_task(mgr.wait_for_decision(item2))
            await asyncio.sleep(0.02)
            mgr.resolve(approval_id=item2.approval_id, user_id="user_a", approved=False, reason="不需要")
            ok2, reason2 = await waiter2
            self.assertFalse(ok2)
            self.assertIn("不需要", reason2)

            # 3. 超时自动拒绝 (Fail-Closed)
            item3, _ = mgr.create_request(
                user_id="user_a", tool_name="mcp_toolkit__eval_math", args_preview="{}", timeout_sec=0.05
            )
            ok3, reason3 = await mgr.wait_for_decision(item3)
            self.assertFalse(ok3)
            self.assertIn("超时", reason3)

        asyncio.run(_run())


class TestBuiltinMCPBridge(unittest.TestCase):
    def test_builtin_mcp_tools_and_safe_math(self):
        async def _run():
            mgr = WebMCPManager()
            try:
                loaded = mgr.startup(config_path=Path("__nonexistent__.json"), include_builtin=True)
                self.assertIn("mcp_toolkit__eval_math", loaded)
                self.assertIn("mcp_toolkit__text_stats", loaded)
                self.assertIn("mcp_toolkit__convert_timezone", loaded)

                math_out = await mgr.call_tool("mcp_toolkit__eval_math", '{"expression": "(10 + 20) * 3 / 2"}')
                self.assertIn("45", math_out)

                # 防超大幂次 DoS 拦截
                dos_out = await mgr.call_tool("mcp_toolkit__eval_math", '{"expression": "2 ** 99999"}')
                self.assertIn("出错", dos_out)

                stats_out = await mgr.call_tool("mcp_toolkit__text_stats", '{"text": "你好 world\\n第二行"}')
                self.assertIn("中文字数: 5", stats_out)
                self.assertIn("英文/数字词数: 1", stats_out)

                tz_out = await mgr.call_tool(
                    "mcp_toolkit__convert_timezone",
                    '{"target_tz": "Asia/Shanghai", "source_tz": "UTC", "time_str": "2026-12-22T00:00:00"}',
                )
                self.assertIn("2026-12-22 08:00:00", tz_out)
            finally:
                mgr.shutdown()

        asyncio.run(_run())


class TestTraceAndEndToEndSSE(unittest.TestCase):
    def test_v4_pricing_and_db_trace_persistence(self):
        cost_peak = estimate_cost_cny("deepseek-flash", 1_000_000, 100_000, 500_000, is_peak=True)
        cost_off = estimate_cost_cny("deepseek-flash", 1_000_000, 100_000, 500_000, is_peak=False)
        self.assertAlmostEqual(cost_peak, 1.82, places=6)
        self.assertAlmostEqual(cost_off, 0.91, places=6)

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            db.init_db(db_path)
            user = db.create_user("alice", "hash", db_path=db_path)
            sess = db.create_session(user["id"], db_path=db_path)
            tracer = TurnTracer(model="deepseek-flash", mode="fast")
            tracer.add_llm_round(
                round_idx=1, latency_ms=120.5, prompt_tokens=1000, completion_tokens=50, cached_tokens=800, tool_names=[]
            )
            db.add_message(
                sess["id"], "assistant", "ok", prompt_tokens=1000, completion_tokens=50, trace=tracer.snapshot(), db_path=db_path, user_id=user["id"]
            )
            msgs = db.get_messages(sess["id"], db_path=db_path, user_id=user["id"])
            self.assertEqual(msgs[0]["trace"]["model"], "deepseek-flash")
            self.assertAlmostEqual(msgs[0]["trace"]["cache_hit_rate"], 0.8, places=4)

    def test_sse_mcp_approval_flow_end_to_end(self):
        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "sse.db"
                old_env = os.environ.get("DB_PATH")
                os.environ["DB_PATH"] = str(db_path)
                mcp = WebMCPManager()
                approvals = ApprovalManager(default_timeout_sec=5.0)
                try:
                    db.init_db()
                    user = db.create_user("bob", "hash")
                    sess = db.create_session(user["id"])
                    mcp.startup(config_path=Path("__none__.json"), include_builtin=True)

                    round_counter = {"n": 0}

                    class _FakeStream:
                        def __init__(self, items):
                            self._items = iter(items)

                        def __aiter__(self):
                            return self

                        async def __anext__(self):
                            try:
                                return next(self._items)
                            except StopIteration:
                                raise StopAsyncIteration

                        async def close(self):
                            return None

                    def _chunk(content=None, tool_calls=None, usage=None):
                        delta = SimpleNamespace(content=content, tool_calls=tool_calls, reasoning_content=None)
                        return SimpleNamespace(
                            choices=[SimpleNamespace(delta=delta, finish_reason="tool_calls" if tool_calls else "stop")]
                            if (content or tool_calls) else [],
                            usage=usage,
                        )

                    class _FakeCompletions:
                        async def create(self, **kwargs):
                            round_counter["n"] += 1
                            if round_counter["n"] == 1:
                                tc = SimpleNamespace(
                                    index=0,
                                    id="call_mcp_1",
                                    function=SimpleNamespace(
                                        name="mcp_toolkit__eval_math",
                                        arguments='{"expression": "6 * 7"}',
                                    ),
                                )
                                return _FakeStream([
                                    _chunk(tool_calls=[tc]),
                                    _chunk(usage=SimpleNamespace(prompt_tokens=500, completion_tokens=20, prompt_cache_hit_tokens=300)),
                                ])
                            return _FakeStream([
                                _chunk(content="计算结果是 42。"),
                                _chunk(usage=SimpleNamespace(prompt_tokens=600, completion_tokens=15, prompt_cache_hit_tokens=500)),
                            ])

                    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
                    events: list[dict] = []

                    gen = chat_stream.generate_chat_sse(
                        client=fake_client,
                        model="deepseek-flash",
                        mode="fast",
                        user_id=user["id"],
                        session_id=sess["id"],
                        updated_session=sess,
                        llm_messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "6*7"}],
                        active_tools=[],
                        approvals=approvals,
                        mcp=mcp,
                    )

                    async for raw in gen:
                        line = raw.strip()
                        if not line.startswith("data: "):
                            continue
                        payload = line[6:].strip()
                        if payload == "[DONE]":
                            break
                        evt = json.loads(payload)
                        events.append(evt)
                        if "approval_request" in evt:
                            aid = evt["approval_request"]["approval_id"]
                            approvals.resolve(approval_id=aid, user_id=user["id"], approved=True)

                    self.assertTrue(any("approval_request" in e for e in events))
                    self.assertTrue(any(e.get("approval_result", {}).get("approved") is True for e in events))
                    self.assertTrue(any("42" in e.get("content", "") for e in events))
                    saved = db.get_messages(sess["id"], user_id=user["id"])
                    self.assertEqual(len(saved), 1)
                    self.assertEqual(saved[0]["trace"]["tool_count"], 1)
                    self.assertEqual(saved[0]["trace"]["steps"][1]["approval"], "approved")
                finally:
                    mcp.shutdown()
                    if old_env is None:
                        os.environ.pop("DB_PATH", None)
                    else:
                        os.environ["DB_PATH"] = old_env

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
