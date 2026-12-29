"""Web 端 Human-in-the-Loop 工具审批管理器（强绑定 user_id 防越权 + 超时 Fail-Closed）。"""

import asyncio
from dataclasses import dataclass, field
import time
import uuid

DEFAULT_APPROVAL_TIMEOUT_SEC = 60.0


@dataclass
class PendingApproval:
    """一条等待前端用户点击允许/拒绝的挂起审批请求。"""

    approval_id: str
    user_id: str
    tool_name: str
    args_preview: str
    timeout_sec: float
    created_at: float = field(default_factory=time.monotonic)
    event: asyncio.Event = field(default_factory=asyncio.Event)
    approved: bool = False
    resolved: bool = False
    reason: str = ""


class ApprovalManager:
    """管理所有挂起中的工具审批请求（单进程异步安全）。"""

    def __init__(self, default_timeout_sec: float = DEFAULT_APPROVAL_TIMEOUT_SEC) -> None:
        self.default_timeout_sec = default_timeout_sec
        self._pending: dict[str, PendingApproval] = {}

    def create_request(
        self,
        *,
        user_id: str,
        tool_name: str,
        args_preview: str,
        timeout_sec: float | None = None,
    ) -> tuple[PendingApproval, dict]:
        """登记待审批请求并返回 (PendingApproval, 推送给前端的 SSE 负载)。"""
        aid = uuid.uuid4().hex
        ttl = self.default_timeout_sec if timeout_sec is None else float(timeout_sec)
        item = PendingApproval(
            approval_id=aid,
            user_id=user_id,
            tool_name=tool_name,
            args_preview=args_preview[:400],
            timeout_sec=ttl,
        )
        self._pending[aid] = item
        payload = {
            "approval_id": aid,
            "tool_name": tool_name,
            # 页面展示完整待执行参数，内存登记只保留短预览。
            "args_preview": args_preview,
            "timeout_sec": ttl,
        }
        return item, payload

    async def wait_for_decision(self, item: PendingApproval) -> tuple[bool, str]:
        """挂起等待用户决策；超时或取消一律返回拒绝（Fail-Closed）。"""
        try:
            remaining = item.created_at + item.timeout_sec - time.monotonic()
            if not item.resolved:
                await asyncio.wait_for(item.event.wait(), timeout=max(0, remaining))
            if item.approved:
                return True, "用户已批准执行"
            return False, item.reason or "用户拒绝了该工具调用"
        except asyncio.TimeoutError:
            return False, f"审批超时（{int(item.timeout_sec)} 秒未确认），已自动拒绝"
        finally:
            self._pending.pop(item.approval_id, None)

    def resolve(
        self,
        *,
        approval_id: str,
        user_id: str,
        approved: bool,
        reason: str = "",
    ) -> dict:
        """处理前端提交的审批结果；强制校验归属用户防 IDOR 越权审批。"""
        item = self._pending.get(approval_id)
        if item is None:
            raise KeyError("审批请求不存在或已过期")
        if item.user_id != user_id:
            raise PermissionError("无权审批其他用户的工具调用请求")
        if item.resolved:
            raise KeyError("该审批请求已处理")
        if time.monotonic() >= item.created_at + item.timeout_sec:
            raise KeyError("审批请求不存在或已过期")

        item.approved = bool(approved)
        item.reason = reason.strip()
        item.resolved = True
        item.event.set()
        return {
            "approval_id": approval_id,
            "tool_name": item.tool_name,
            "approved": item.approved,
        }

    def cancel(self, approval_id: str) -> None:
        """客户端断开连接时清理挂起项，避免内存泄漏。"""
        item = self._pending.pop(approval_id, None)
        if item is not None:
            item.resolved = True
            item.approved = False
            item.reason = "审批已取消"
            item.event.set()


# 全局单例，供 FastAPI 路由与 chat_stream 共用
approval_manager = ApprovalManager()
