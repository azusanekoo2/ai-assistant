"""聊天 SSE 的连接生命周期、保活与可公开的错误分类。"""

import asyncio
import logging

import anyio
from fastapi.responses import StreamingResponse
from openai import APIConnectionError, APITimeoutError

from completion_round import IncompleteReply

logger = logging.getLogger(__name__)
HEARTBEAT_SECONDS = 15


def public_error(exc):
    """供应商异常原文可能包含凭证、请求内容或调试信息，不进入 SSE、Trace 或日志。"""
    if isinstance(exc, IncompleteReply):
        return str(exc)
    status = getattr(exc, "status_code", None)
    if status in (401, 403):
        return "对话服务鉴权失败，请检查模型密钥或访问权限"
    if status == 429:
        return "对话服务达到请求上限，请稍后重试或检查可用额度"
    if isinstance(exc, (APITimeoutError, TimeoutError)) or status == 408:
        return "对话服务响应超时，请稍后重试"
    if isinstance(exc, (APIConnectionError, ConnectionError)):
        return "暂时无法连接对话服务，请稍后重试"
    return "本次回复未能完成，请稍后重试"


async def close_safely(resource):
    close = getattr(resource, "close", None)
    if close is None:
        return
    with anyio.move_on_after(5, shield=True):
        try:
            await close()
        except Exception as exc:
            logger.warning("关闭对话连接失败 (%s)", type(exc).__name__)


async def keepalive(events, seconds=HEARTBEAT_SECONDS):
    """慢模型、工具或审批等待时发送 SSE 注释。下游断开时取消上游读取。"""
    pending = None
    try:
        while True:
            pending = asyncio.create_task(anext(events))
            while not pending.done():
                done, _ = await asyncio.wait({pending}, timeout=seconds)
                if not done:
                    yield ": keep-alive\n\n"
            try:
                item = pending.result()
            except StopAsyncIteration:
                return
            pending = None
            yield item
    finally:
        with anyio.CancelScope(shield=True):
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await events.aclose()


class ChatResponse(StreamingResponse):
    """即使发送 HTTP 头或某一帧时断连，也显式关闭生成器和本次请求的客户端。"""

    def __init__(self, events, client):
        self.client = client
        super().__init__(
            keepalive(events), media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    async def stream_response(self, send):
        try:
            await super().stream_response(send)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await self.body_iterator.aclose()
                finally:
                    await close_safely(self.client)
