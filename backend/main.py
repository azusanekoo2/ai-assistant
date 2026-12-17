"""个人 AI 知识助手 - 阶段 3：SQLite 持久化 + Agentic Hybrid RAG 个人知识库。"""

import json
import os
from pathlib import Path
from typing import AsyncGenerator

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

import db
import rag

# 1. 加载本地 .env 密钥配置
ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH)

# 2. 启动时自动初始化并平滑升级 SQLite 表结构
db.init_db()

MAX_HISTORY_MESSAGES = 20
MAX_TOOL_ROUNDS = 3
MAX_DISPLAY_SOURCES = 6  # 前端引用卡片与数据库最多保留最相关的前 N 条来源

BASE_SYSTEM_PROMPT = "你是一个简洁、耐心、乐于助人的 AI 助手，请使用中文回答。"
RAG_SYSTEM_PROMPT = (
    "你是一个简洁、耐心、乐于助人的个人知识助手，请使用中文回答。\n"
    "用户的本地知识库中已上传资料，你可以使用 `list_documents` 查看文档列表，"
    "使用 `search_documents` 检索相关片段。\n"
    "规则：\n"
    "1. 如果问题可能涉及用户上传的资料、笔记或特定文档内容，先调用工具检索再回答。\n"
    "2. 如果是日常闲聊或通用常识，无需调用工具，直接回答。\n"
    "3. 基于检索片段回答时，请据实作答并在关键结论旁注明来源，例如 `[文件名 #片段2]`；"
    "若知识库中查无相关内容，请坦诚告知。"
)

# 仅在知识库非空时挂载给 DeepSeek 的 RAG 工具说明书（OpenAI Tool Calling 标准格式）
RAG_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_documents",
            "description": "列出用户当前已上传到个人知识库中的所有文档名称和切片数量。",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_documents",
            "description": "在用户的个人知识库中进行混合检索（向量语义 + 关键词），返回最相关的文档原文片段。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "要检索的语义问题或核心关键词",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "返回最相关片段的数量（默认 4，范围 1~6）",
                        "minimum": 1,
                        "maximum": 6,
                    },
                },
                "required": ["query"],
            },
        },
    },
]

app = FastAPI(
    title="个人 AI 知识助手 API",
    description="阶段 3：SQLite 多轮会话 + Gemini Embedding 混合检索 Agentic RAG",
    version="0.3.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    """流式聊天请求体：支持传入已有 session_id，不传则自动新建会话。"""

    message: str = Field(..., min_length=1, description="用户输入的问题内容")
    session_id: str | None = Field(default=None, description="所属会话 ID（可选）")


def get_deepseek_client() -> tuple[AsyncOpenAI, str]:
    """读取环境变量并创建异步 DeepSeek 客户端。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip()
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()

    if not api_key or "请替换" in api_key:
        raise HTTPException(
            status_code=400,
            detail="尚未配置有效的 DEEPSEEK_API_KEY，请先编辑 backend/.env 文件填入真实密钥并重启后端。",
        )

    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    return client, model


@app.get("/api/health", summary="健康检查")
async def health_check():
    """检查后端、DeepSeek Key 与 Gemini Embedding Key 配置状态。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    key_ready = bool(api_key) and ("请替换" not in api_key)
    _, _, embedding_model = rag.get_embedding_config()
    return {
        "status": "ok",
        "key_configured": key_ready,
        "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        "embedding_configured": rag.is_embedding_configured(),
        "embedding_model": embedding_model,
    }


# ==================== 会话管理接口 ====================


@app.get("/api/sessions", summary="获取历史会话列表")
async def list_sessions():
    """按最近活跃时间倒序返回所有历史会话。"""
    return {"sessions": db.list_sessions()}


@app.delete("/api/sessions/{session_id}", summary="删除指定会话")
async def delete_session(session_id: str):
    """删除会话及其关联的所有历史消息（外键级联删除）。"""
    deleted = db.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return {"deleted": True, "id": session_id}


@app.get("/api/sessions/{session_id}/messages", summary="获取指定会话的历史消息")
async def get_session_messages(session_id: str):
    """前端切换左侧历史会话时调用，加载该会话的全部聊天记录及引用来源。"""
    session = db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    messages = db.get_messages(session_id)
    return {"session": session, "messages": messages}


# ==================== 知识库文档管理接口（阶段 3 新增） ====================


@app.get("/api/documents", summary="获取知识库文档列表")
async def list_documents():
    """返回用户已上传并完成向量化的全部文档。"""
    return {"documents": db.list_documents()}


@app.post("/api/documents", summary="上传文档并执行切块与向量化入库")
async def upload_document(file: UploadFile = File(...)):
    """接收 .txt / .md / .pdf 文件 → 解析文字 → 切块 → Gemini Embedding → 存入 SQLite。"""
    filename = file.filename or "untitled.txt"
    raw_bytes = await file.read()
    try:
        doc = await rag.ingest_document(filename=filename, raw_bytes=raw_bytes)
        return doc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"向量化或入库失败: {exc}")


@app.delete("/api/documents/{doc_id}", summary="删除知识库文档")
async def delete_document(doc_id: str):
    """删除文档（外键级联自动清空对应切片与向量）。"""
    deleted = db.delete_document(doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    return {"deleted": True, "id": doc_id}


# ==================== 工具执行辅助函数 ====================


async def _execute_rag_tool(
    fn_name: str,
    raw_args: str,
) -> tuple[str, list[dict]]:
    """执行单个 RAG 工具，返回 (给模型看的文本结果, 命中的结构化引用列表)。"""
    try:
        args = json.loads(raw_args) if raw_args.strip() else {}
    except json.JSONDecodeError:
        args = {}

    if fn_name == "list_documents":
        docs = db.list_documents()
        if not docs:
            return "知识库当前为空，没有任何文档。", []
        lines = [
            f"- {doc['filename']}（共 {doc['chunk_count']} 个片段）"
            for doc in docs
        ]
        return "知识库中的文档列表：\n" + "\n".join(lines), []

    if fn_name == "search_documents":
        query = str(args.get("query", "")).strip()
        if not query:
            return "检索失败：未提供有效的 query 关键词。", []

        raw_top_k = args.get("top_k", 4)
        top_k = max(1, min(6, int(raw_top_k))) if isinstance(raw_top_k, int) else 4

        hits = await rag.hybrid_search(query=query, top_k=top_k)
        if not hits:
            return f"在知识库中未检索到与“{query}”高度相关的片段。", []

        formatted = []
        for idx, hit in enumerate(hits, start=1):
            formatted.append(
                f"[{idx}] 来源：{hit['filename']} #片段{hit['chunk_index']} "
                f"(语义相似度 {hit['vector_score']:.2f}, 关键词分 {hit['keyword_score']:.2f})\n"
                f"{hit['content']}"
            )
        return "\n\n---\n\n".join(formatted), hits

    return f"未知工具：{fn_name}", []


# ==================== 流式多轮对话 + Agentic RAG 接口 ====================


@app.post("/api/chat", summary="流式多轮对话与 Agentic RAG 接口（SSE）")
async def chat_stream(req: ChatRequest):
    """接收用户消息 → 落库 → 拼接历史上下文 → 按需触发 Agentic RAG 工具检索 → 流式回复并落库。"""
    user_message = req.message.strip()
    if not user_message:
        raise HTTPException(status_code=400, detail="消息内容不能为空白字符")

    client, model = get_deepseek_client()

    # 1. 确认或自动创建所属会话
    if req.session_id:
        session = db.get_session(req.session_id)
        if not session:
            raise HTTPException(status_code=404, detail="指定的会话不存在")
    else:
        session = db.create_session()

    session_id = session["id"]

    # 2. 存入用户消息并读取最近历史上下文
    db.add_message(session_id, "user", user_message)
    updated_session = db.get_session(session_id)
    history = db.get_messages(session_id, limit=MAX_HISTORY_MESSAGES)

    # 3. 只有当知识库里真的上传了文档时，才挂载 RAG 工具，零文档时保持零开销极速直连
    has_docs = len(db.list_documents()) > 0
    system_prompt = RAG_SYSTEM_PROMPT if has_docs else BASE_SYSTEM_PROMPT

    llm_messages: list[dict] = [{"role": "system", "content": system_prompt}] + [
        {"role": msg["role"], "content": msg["content"]} for msg in history
    ]

    async def event_generator() -> AsyncGenerator[str, None]:
        active_stream = None
        chunks: list[str] = []
        # 按 (doc_id, chunk_index) 去重收集本轮命中的所有引用来源，用于前端卡片与持久化
        sources_map: dict[tuple[str, int], dict] = {}

        def get_top_sources() -> list[dict]:
            """按综合相关度得分从高到低排序，只保留最相关的前 MAX_DISPLAY_SOURCES 条。"""
            ranked = sorted(
                sources_map.values(),
                key=lambda item: item.get("score", 0.0),
                reverse=True,
            )
            return ranked[:MAX_DISPLAY_SOURCES]

        try:
            meta_payload = json.dumps({"session": updated_session}, ensure_ascii=False)
            yield f"data: {meta_payload}\n\n"

            for round_idx in range(MAX_TOOL_ROUNDS):
                # 最后一轮不再传 tools，强制模型基于已有检索结果总结作答，彻底杜绝死循环
                use_tools = has_docs and (round_idx < MAX_TOOL_ROUNDS - 1)
                create_kwargs: dict = {
                    "model": model,
                    "messages": llm_messages,
                    "stream": True,
                }
                if use_tools:
                    create_kwargs["tools"] = RAG_TOOLS
                    create_kwargs["tool_choice"] = "auto"

                active_stream = await client.chat.completions.create(**create_kwargs)

                round_text_parts: list[str] = []
                tool_calls_acc: dict[int, dict] = {}

                async for chunk in active_stream:
                    choice = chunk.choices[0]
                    delta = choice.delta

                    # 情况 A：模型正常流式吐字
                    if delta.content:
                        round_text_parts.append(delta.content)
                        chunks.append(delta.content)
                        payload = json.dumps({"content": delta.content}, ensure_ascii=False)
                        yield f"data: {payload}\n\n"

                    # 情况 B：模型决定调用工具（流式模式下参数会分片抵达，按 index 拼接）
                    if delta.tool_calls:
                        for tc in delta.tool_calls:
                            entry = tool_calls_acc.setdefault(
                                tc.index,
                                {
                                    "id": "",
                                    "type": "function",
                                    "function": {"name": "", "arguments": ""},
                                },
                            )
                            if tc.id:
                                entry["id"] = tc.id
                            if tc.function and tc.function.name:
                                entry["function"]["name"] += tc.function.name
                            if tc.function and tc.function.arguments:
                                entry["function"]["arguments"] += tc.function.arguments

                await active_stream.close()
                active_stream = None

                # 没有工具调用，说明最终回答已吐完，结束循环
                if not tool_calls_acc:
                    break

                # 把模型本轮的工具调用请求记入上下文，准备逐个执行并回传结果
                ordered_calls = [tool_calls_acc[i] for i in sorted(tool_calls_acc)]
                llm_messages.append(
                    {
                        "role": "assistant",
                        "content": "".join(round_text_parts) or None,
                        "tool_calls": ordered_calls,
                    }
                )

                for tc in ordered_calls:
                    fn_name = tc["function"]["name"]
                    raw_args = tc["function"]["arguments"]

                    # 解析展示用的简短提示，通知前端“正在检索知识库”
                    detail = ""
                    try:
                        parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                        detail = str(parsed_args.get("query", "")).strip()
                    except json.JSONDecodeError:
                        pass

                    calling_event = json.dumps(
                        {
                            "tool_event": {
                                "status": "calling",
                                "name": fn_name,
                                "detail": detail,
                            }
                        },
                        ensure_ascii=False,
                    )
                    yield f"data: {calling_event}\n\n"

                    try:
                        tool_result, hits = await _execute_rag_tool(fn_name, raw_args)
                    except Exception as tool_exc:
                        tool_result = f"工具执行失败：{tool_exc}"
                        hits = []

                    # 合并去重本轮检索命中的原文片段，并实时推送给前端渲染引用卡片
                    for hit in hits:
                        key = (hit["doc_id"], hit["chunk_index"])
                        if key not in sources_map or hit["score"] > sources_map[key]["score"]:
                            sources_map[key] = hit

                    done_event = json.dumps(
                        {
                            "tool_event": {
                                "status": "done",
                                "name": fn_name,
                                "detail": detail,
                                "hits": len(hits),
                            }
                        },
                        ensure_ascii=False,
                    )
                    yield f"data: {done_event}\n\n"

                    if sources_map:
                        sources_payload = json.dumps(
                            {"sources": get_top_sources()},
                            ensure_ascii=False,
                        )
                        yield f"data: {sources_payload}\n\n"

                    llm_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": tool_result,
                        }
                    )

            yield "data: [DONE]\n\n"

        except Exception as exc:
            error_payload = json.dumps(
                {"error": f"调用大模型失败: {exc}"},
                ensure_ascii=False,
            )
            yield f"data: {error_payload}\n\n"
            yield "data: [DONE]\n\n"

        finally:
            if active_stream is not None:
                try:
                    await active_stream.close()
                except Exception:
                    pass

            full_reply = "".join(chunks)
            if full_reply:
                saved_sources = get_top_sources() if sources_map else None
                db.add_message(
                    session_id,
                    "assistant",
                    full_reply,
                    sources=saved_sources,
                )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
