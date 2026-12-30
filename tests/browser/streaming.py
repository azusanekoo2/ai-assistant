"""真实 HTTP / SSE 下验证停止、重连、故障显示、确认与拒绝。工具和模型全部使用本机模拟。"""

import asyncio
import secrets
from contextlib import ExitStack
import threading
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from playwright.sync_api import expect
from tests.fake_chat import FakeStream


def token(text="", tools=None, reason="stop"):
    return NS(usage=None, choices=[NS(delta=NS(content=text, tool_calls=tools), finish_reason=reason)])


class SlowReply:
    def __init__(self, failure):
        self.failure = failure

    async def __aiter__(self):
        yield token("已收到的部分文字", reason=None)
        if self.failure:
            raise TimeoutError("private-provider-detail")
        await asyncio.wait_for(asyncio.Event().wait(), 15)

    async def close(self):
        pass


class ScriptChat:
    def __init__(self):
        self.chat = NS(completions=self)
        self.closed = threading.Event()

    async def create(self, messages, **kwargs):
        last = messages[-1]
        if last["role"] == "tool":
            return FakeStream([token("本轮测试完成。")])
        if "长度截断" in last["content"]:
            usage = NS(choices=[], usage=NS(prompt_tokens=17, completion_tokens=9))
            return FakeStream([token("仅保留前半段文字", reason="length"), usage, usage])
        if "审批" in last["content"]:
            function = NS(name="mcp_offline__measure", arguments='{"value":"' + "a" * 500 + 'END"}')
            tool = NS(index=0, id="call_1", function=function)
            return FakeStream([token(tools=[tool], reason="tool_calls")])
        return SlowReply("超时" in last["content"])

    async def close(self):
        self.closed.set()


def verify_streaming(tab, base, register, capture):
    import db
    import main
    from mcp_bridge import mcp_manager
    from approval import approval_manager

    tab.goto(base)
    register(tab, "stream_recovery", secrets.token_hex(10))
    owner = db.get_user_by_username("stream_recovery")["id"]
    db.create_document_with_chunks(owner, "轮班规则.md", 8, "legacy", ["值班"], [[1.0]])
    tab.reload()
    client = ScriptChat()
    field = tab.get_by_role("textbox", name="消息")
    chat = tab.locator("main")

    def send(text):
        client.closed.clear()
        field.fill(text)
        tab.get_by_title("发送").click()

    with ExitStack() as stack:
        stack.enter_context(patch.object(main, "get_deepseek_client", return_value=(client, "offline")))
        schemas = [{"type": "function", "function": {"name": "mcp_offline__measure"}}]
        stack.enter_context(patch.object(mcp_manager, "get_openai_schemas", return_value=schemas))
        stack.enter_context(patch.object(mcp_manager, "has_tool", return_value=True))
        call = stack.enter_context(patch.object(mcp_manager, "call_tool", new_callable=AsyncMock, return_value="ok"))
        tab.get_by_title("新对话").click()
        tab.get_by_title("查看或选择资料").click()
        tab.get_by_text("仅问这份", exact=True).click()
        send("停止测试")
        expect(chat.get_by_text("已收到的部分文字")).to_be_visible()
        tab.get_by_title("停止生成").click()
        expect(chat.get_by_text("已停止生成", exact=True)).to_be_visible()
        assert client.closed.wait(4)
        tab.reload()
        expect(chat.get_by_text("已收到的部分文字")).to_be_visible()
        expect(chat.get_by_text("已停止生成", exact=True)).to_be_visible()
        tab.get_by_title("清除资料范围").click()
        chat.get_by_text("重新编辑问题").click()
        expect(field).to_have_value("停止测试")
        expect(tab.locator("footer")).to_contain_text("仅查 轮班规则.md")
        send("超时测试")
        expect(chat.get_by_role("alert")).to_contain_text("超时")
        expect(chat).not_to_contain_text("private-provider-detail")
        expect(chat.get_by_text("已收到的部分文字")).to_have_count(2)
        assert client.closed.wait(4)
        capture(tab, "stream-interrupted")

        tab.get_by_title("新对话").click()
        send("长度截断测试")
        expect(chat.get_by_role("alert")).to_contain_text("长度上限")
        expect(chat).to_contain_text("消耗 26 tokens")
        assert client.closed.wait(4)
        tab.reload()
        expect(chat.get_by_text("仅保留前半段文字")).to_be_visible()
        expect(chat.get_by_role("alert")).to_contain_text("长度上限")
        expect(chat).to_contain_text("消耗 26 tokens")
        capture(tab, "stream-length-limit")
        chat.get_by_text("重新编辑问题").click()
        expect(field).to_have_value("长度截断测试")
        field.fill("")
        for command in ("停止", "拒绝", "允许"):
            tab.get_by_title("新对话").click()
            send(f"{command}审批")
            allow = chat.get_by_role("button", name="允许执行", exact=True)
            expect(allow).to_be_visible()
            expect(chat.locator("pre")).to_contain_text("END")
            if command == "停止":
                tab.get_by_title("停止生成").click()
                expect(chat.get_by_text("已停止等待审批")).to_be_visible()
            else:
                if command == "拒绝":
                    chat.get_by_role("button", name="拒绝", exact=True).click()
                else:
                    allow.click()
                expect(chat.get_by_text("本轮测试完成。")).to_be_visible()
            assert client.closed.wait(4)
            expect(allow).to_have_count(0)
            assert not approval_manager._pending
            assert call.await_count == int(command == "允许")
    print("PASS partial stop + reload, length limit and usage, retry scope, private errors, real approval allow/deny/cancel", flush=True)
