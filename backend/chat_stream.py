"""流式多轮对话与 Agent 执行流（集成 Trace 追踪、网页人工审批流、MCP 与 V4 双模切换）。"""

import json
import logging
import os
import time
from typing import AsyncGenerator

import anyio

import agent
from chat_transport import close_safely, public_error
from approval import ApprovalManager, approval_manager
import db
from mcp_bridge import WebMCPManager, mcp_manager
from completion_round import CompletionRound, IncompleteReply
from trace_util import TurnTracer

MAX_DISPLAY_SOURCES = 6


def resolve_chat_model(mode: str, default_model: str) -> tuple[str, str]:
    """根据前端选择的快速/深度模式解析目标模型（支持环境变量覆写，向下兼容旧配置）。"""
    cleaned = (mode or "fast").strip().lower()
    if cleaned == "deep":
        deep_model = os.getenv("DEEPSEEK_DEEP_MODEL", "deepseek-v4-pro").strip() or "deepseek-v4-pro"
        return deep_model, "deep"
    fast_model = os.getenv("DEEPSEEK_FAST_MODEL", "").strip() or default_model
    return fast_model, "fast"


def _build_mcp_prompt_suffix(mcp: WebMCPManager) -> str:
    tools = mcp.list_tools_info()
    if not tools:
        return ""
    names = "、".join(f"`{t['name']}`" for t in tools)
    return (
        f"\n- 扩展 MCP 工具（执行前会弹窗请用户确认）：{names}。"
        "当涉及精确算术、字数统计或时区换算等确定性计算时，可优先调用对应 MCP 工具；"
        "若用户拒绝了审批，请礼貌说明并直接尽力用纯文字回答，不要重复强行发起同一调用。"
    )


async def generate_chat_sse(
    *,
    client,
    model: str,
    mode: str,
    user_id: str,
    session_id: str,
    updated_session: dict,
    llm_messages: list[dict],
    active_tools: list[dict],
    document_ids: list[str] | None = None,
    library_only: bool = False,
    parent_message_id: int | None = None,
    selected_sources: list[dict] | None = None,
    approvals: ApprovalManager = approval_manager,
    mcp: WebMCPManager = mcp_manager,
) -> AsyncGenerator[str, None]:
    """生成 SSE 事件流：支持实时内容、工具事件、人工审批挂起、引用卡片、Trace 与 Token 统计。"""
    active_stream = None
    chunks: list[str] = []
    sources_map: dict[tuple, dict] = {}
    tracer = TurnTracer(model=model, mode=mode)
    saved_assistant = False
    outcome = "stopped"
    failure = {}
    pending_approval_id: str | None = None

    # 全库检索没有显式的文档 ID，仍然必须关闭外部工具、提示词和审批入口。
    external = document_ids is None and not library_only and not selected_sources
    if selected_sources:
        all_tools = []
    elif external:
        all_tools = active_tools + mcp.get_openai_schemas()
    else:
        all_tools = [tool for tool in active_tools if tool in agent.RAG_TOOLS]
    mcp_suffix = _build_mcp_prompt_suffix(mcp) if external else ""
    if mcp_suffix and llm_messages and llm_messages[0].get("role") == "system":
        llm_messages = [
            {"role": "system", "content": llm_messages[0]["content"] + mcp_suffix},
            *llm_messages[1:],
        ]

    def get_top_sources() -> list[dict]:
        if selected_sources:
            return selected_sources
        doc_sources = sorted(
            (item for item in sources_map.values() if item.get("type") != "web"),
            key=lambda item: item.get("score", 0.0),
            reverse=True,
        )
        web_sources = [item for item in sources_map.values() if item.get("type") == "web"]
        return (doc_sources + web_sources)[:MAX_DISPLAY_SOURCES]

    def snapshot():
        trace = tracer.snapshot()
        if library_only:
            trace["library_only"] = True
        if parent_message_id is not None:
            trace["parent_message_id"] = parent_message_id
        if outcome != "complete":
            trace["finish_status"] = outcome
            trace.update(failure)
        return trace

    async def persist_assistant_reply():
        nonlocal saved_assistant
        if saved_assistant:
            return
        # 在写库前标记，只允许一次提交尝试，防止响应取消和 finally 重复入库。
        saved_assistant = True
        full_reply = "".join(chunks)
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(lambda: db.add_message(
                session_id, "assistant", full_reply, user_id=user_id,
                sources=get_top_sources() or None,
                prompt_tokens=tracer.prompt_tokens, completion_tokens=tracer.completion_tokens,
                trace=snapshot(),
            ))

    async def summary_frame():
        final_trace = snapshot()
        usage_payload = {
            "usage": await anyio.to_thread.run_sync(db.get_user_usage, user_id),
            "turn_usage": {
                "prompt_tokens": tracer.prompt_tokens,
                "completion_tokens": tracer.completion_tokens,
                "cached_tokens": tracer.cached_tokens,
                "total_tokens": tracer.prompt_tokens + tracer.completion_tokens,
                "cost_cny": final_trace["cost_cny"],
            },
            "trace": final_trace,
        }
        return f"data: {json.dumps(usage_payload, ensure_ascii=False)}\n\n"

    try:
        yield f"data: {json.dumps({'session': updated_session}, ensure_ascii=False)}\n\n"

        if selected_sources:
            yield f"data: {json.dumps({'sources': selected_sources}, ensure_ascii=False)}\n\n"

        for round_idx in range(agent.MAX_TOOL_ROUNDS):
            use_tools = round_idx < agent.MAX_TOOL_ROUNDS - 1
            create_kwargs: dict = {
                "model": model,
                "messages": llm_messages,
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if use_tools and all_tools:
                create_kwargs["tools"] = all_tools
                create_kwargs["tool_choice"] = "auto"

            current = CompletionRound()
            calls = []
            active_stream = await client.chat.completions.create(**create_kwargs)
            try:
                async for chunk in active_stream:
                    text = current.accept(chunk)
                    if text:
                        chunks.append(text)
                        yield f"data: {json.dumps({'content': text}, ensure_ascii=False)}\n\n"
                calls = current.validated_calls(create_kwargs.get("tools"))
            finally:
                current.record(tracer, round_idx + 1, calls)
                await close_safely(active_stream)
                active_stream = None

            yield f"data: {json.dumps({'trace': tracer.snapshot()}, ensure_ascii=False)}\n\n"
            if not calls:
                break

            assistant_msg: dict = {
                "role": "assistant",
                "content": "".join(current.content) or None,
                "tool_calls": [tc for tc, _ in calls],
            }
            if current.reasoning:
                assistant_msg["reasoning_content"] = "".join(current.reasoning)
            llm_messages.append(assistant_msg)

            for tc, parsed_args in calls:
                fn_name = tc["function"]["name"]
                raw_args = tc["function"]["arguments"]
                detail = str(
                    parsed_args.get("query")
                    or parsed_args.get("url")
                    or parsed_args.get("expression")
                    or parsed_args.get("target_tz")
                    or str(parsed_args.get("text", ""))[:40]
                    or ""
                ).strip()

                approval_status: str | None = None
                is_mcp = external and mcp.has_tool(fn_name)
                t0_tool = time.perf_counter()

                # 外部/MCP 工具强制走网页端 Human-in-the-Loop 审批流
                if is_mcp:
                    pending, payload = approvals.create_request(
                        user_id=user_id,
                        tool_name=fn_name,
                        args_preview=raw_args or "{}",
                    )
                    pending_approval_id = pending.approval_id
                    yield f"data: {json.dumps({'approval_request': payload}, ensure_ascii=False)}\n\n"
                    approved, reason = await approvals.wait_for_decision(pending)
                    pending_approval_id = None
                    approval_status = "approved" if approved else "denied"
                    yield f"data: {json.dumps({'approval_result': {'approval_id': pending.approval_id, 'tool_name': fn_name, 'approved': approved, 'reason': reason}}, ensure_ascii=False)}\n\n"
                    if not approved:
                        tool_result = f"工具调用未执行：{reason}"
                        tracer.add_tool_step(
                            round_idx=round_idx + 1,
                            name=fn_name,
                            detail=detail or raw_args,
                            latency_ms=(time.perf_counter() - t0_tool) * 1000.0,
                            status="denied",
                            approval="denied",
                        )
                        yield f"data: {json.dumps({'trace': tracer.snapshot()}, ensure_ascii=False)}\n\n"
                        llm_messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_result})
                        continue

                yield f"data: {json.dumps({'tool_event': {'status': 'calling', 'name': fn_name, 'detail': detail}}, ensure_ascii=False)}\n\n"

                hits: list[dict] = []
                tool_status = "ok"
                try:
                    if is_mcp:
                        tool_result = await mcp.call_tool(fn_name, raw_args)
                    else:
                        tool_result, hits = await agent.execute_agent_tool(
                            user_id=user_id,
                            fn_name=fn_name,
                            raw_args=raw_args,
                            document_ids=document_ids, library_only=library_only,
                        )
                except Exception as tool_exc:
                    logging.getLogger(__name__).warning("工具调用失败 (%s)", type(tool_exc).__name__)
                    tool_result = "工具执行失败，未取得可用结果。请说明限制，不要编造结果。"
                    tool_status = "error"

                for hit in hits:
                    if hit.get("type") == "web":
                        sources_map.setdefault(("web", hit.get("url", "")), hit)
                    else:
                        key = ("doc", hit["doc_id"], hit["chunk_index"])
                        if key not in sources_map or hit.get("score", 0.0) > sources_map[key].get("score", 0.0):
                            sources_map[key] = hit

                tracer.add_tool_step(
                    round_idx=round_idx + 1,
                    name=fn_name,
                    detail=detail,
                    latency_ms=(time.perf_counter() - t0_tool) * 1000.0,
                    status=tool_status,
                    approval=approval_status,
                    hits=len(hits),
                )
                yield f"data: {json.dumps({'tool_event': {'status': 'done', 'name': fn_name, 'detail': detail, 'hits': len(hits)}}, ensure_ascii=False)}\n\n"
                yield f"data: {json.dumps({'trace': tracer.snapshot()}, ensure_ascii=False)}\n\n"
                if sources_map:
                    yield f"data: {json.dumps({'sources': get_top_sources()}, ensure_ascii=False)}\n\n"

                llm_messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_result})

        outcome = "complete"
        await persist_assistant_reply()
        yield await summary_frame()
        yield "data: [DONE]\n\n"

    except Exception as exc:
        outcome = "failed"
        failure["finish_message"] = public_error(exc)
        if isinstance(exc, IncompleteReply):
            failure["finish_reason"] = exc.code
        logging.getLogger(__name__).warning("对话处理失败 (%s)", type(exc).__name__)
        await persist_assistant_reply()
        if tracer.prompt_tokens or tracer.completion_tokens:
            yield await summary_frame()
        yield f"data: {json.dumps({'error': failure['finish_message']}, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"
    finally:
        if pending_approval_id is not None:
            approvals.cancel(pending_approval_id)
        await close_safely(active_stream)
        await persist_assistant_reply()
