"""个人 AI 知识助手 - 阶段 4：多用户 JWT 鉴权 + Token 统计 + Agentic Hybrid RAG + 容器化托管。"""

import json
import os
import sqlite3
from pathlib import Path
from typing import AsyncGenerator

import uvicorn
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

import auth
import db
import rag
import web_tools

# 1. 加载本地 .env 密钥配置（容器环境中可直接由平台环境变量注入）
ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH)

# 2. 启动时自动初始化并平滑升级 SQLite 表结构（含 WAL 并发模式与老库补列）
db.init_db()

MAX_HISTORY_MESSAGES = 20
MAX_TOOL_ROUNDS = 4
MAX_DISPLAY_SOURCES = 6  # 前端引用卡片与数据库最多保留最相关的前 N 条来源

BASE_SYSTEM_PROMPT = (
    "你是一个简洁、耐心、乐于助人的 AI 助手，请使用中文回答，并善用 Markdown 格式排版。\n"
    "你可以使用 `web_search` 联网搜索实时资料，使用 `fetch_webpage` 读取指定公网网页的正文内容。\n"
    "规则：\n"
    "1. 如果是日常闲聊、通用常识或常规编程问题，无需调用工具，直接回答。\n"
    "2. 如果问题涉及最新新闻、实时信息、最新库版本，或用户明确要求联网/提供了网址，再调用对应工具获取信息。\n"
    "3. 基于搜索或网页内容回答时，请据实作答并自然标注参考来源；查无确切信息请坦诚说明。"
)
RAG_SYSTEM_PROMPT = (
    "你是一个简洁、耐心、乐于助人的个人知识助手，请使用中文回答，并善用 Markdown 格式排版。\n"
    "你可以使用以下两类工具：\n"
    "- 个人知识库：`list_documents` 查看已上传文档，`search_documents` 检索私有笔记片段。\n"
    "- 联网工具：`web_search` 搜索公网实时信息，`fetch_webpage` 读取指定网页正文。\n"
    "规则：\n"
    "1. 如果问题可能涉及用户上传的资料、笔记或特定文档，优先调用知识库工具检索。\n"
    "2. 如果问题涉及最新新闻、外部实时信息或用户贴出的网址，再调用联网工具。\n"
    "3. 如果是日常闲聊或通用常识，无需调用工具，直接回答。\n"
    "4. 基于检索片段回答时，必须严格忠实于对应条目的原文并注明来源（如 `[文件名 #片段2]` 或网页标题），"
    "严禁补充原文未提及的操作步骤、严禁将相邻条目的编号或联系方式张冠李戴；若查无相关内容，请坦诚告知。"
)

# 联网搜索与网页读取工具（全员默认可用）
WEB_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "联网搜索公开网页，获取最新新闻、技术文档、实时事实或相关链接。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "精准的搜索关键词",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "返回结果条数（默认 5，范围 1~6）",
                        "minimum": 1,
                        "maximum": 6,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_webpage",
            "description": "读取指定 http/https 公网网页的正文纯文本内容，适合精读用户贴出的链接或搜索结果详情页。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "完整的公网网页 URL（以 http:// 或 https:// 开头）",
                    },
                },
                "required": ["url"],
            },
        },
    },
]

# 仅在当前用户知识库非空时挂载给 DeepSeek 的 RAG 工具说明书（OpenAI Tool Calling 标准格式）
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
    description="阶段 5：多用户 JWT 鉴权 + Agentic Hybrid RAG + 联网搜索与网页读取",
    version="0.5.0",
)

# 支持通过 CORS_ORIGINS 环境变量扩展跨域白名单（同源容器部署时无需额外配置）
_default_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
_extra_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_default_origins + _extra_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class AuthRequest(BaseModel):
    """注册与登录统一请求体。"""

    username: str = Field(..., min_length=1, max_length=64, description="用户名")
    password: str = Field(..., min_length=1, max_length=128, description="登录密码")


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


@app.get("/api/health", summary="健康检查（匿名可访问，用于容器与云平台探针）")
async def health_check():
    """检查后端、DeepSeek Key 与 Gemini Embedding Key 配置状态（不暴露任何密钥值）。"""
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


# ==================== 多用户认证接口（阶段 4 新增） ====================


@app.post("/api/auth/register", summary="注册新账号并签发 JWT")
async def register(req: AuthRequest):
    """校验用户名与密码 → bcrypt 哈希落库 → 自动签发 JWT 登录通行证。"""
    try:
        username = auth.validate_username(req.username)
        password = auth.validate_password(req.password)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if db.get_user_by_username(username):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该用户名已被注册，请换一个用户名",
        )

    password_hash = auth.hash_password(password)
    try:
        user = db.create_user(username=username, password_hash=password_hash)
    except sqlite3.IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该用户名已被注册，请换一个用户名",
        )

    token = auth.create_access_token(user_id=user["id"], username=user["username"])
    usage = db.get_user_usage(user["id"])
    return {
        "token": token,
        "user": user,
        "usage": usage,
    }


@app.post("/api/auth/login", summary="账号密码登录并签发 JWT")
async def login(req: AuthRequest):
    """校验用户名与 bcrypt 密码哈希，成功后返回 JWT 与累计 Token 用量。"""
    user_record = db.get_user_by_username(req.username)
    if not user_record or not auth.verify_password(
        req.password, user_record["password_hash"]
    ):
        # 故意不区分“账号不存在”和“密码错”，防止恶意枚举已注册用户名
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    public_user = {
        "id": user_record["id"],
        "username": user_record["username"],
        "created_at": user_record["created_at"],
    }
    token = auth.create_access_token(
        user_id=public_user["id"],
        username=public_user["username"],
    )
    usage = db.get_user_usage(public_user["id"])
    return {
        "token": token,
        "user": public_user,
        "usage": usage,
    }


@app.get("/api/auth/me", summary="获取当前登录用户信息与累计 Token 消耗")
async def get_me(current_user: dict = Depends(auth.get_current_user)):
    """前端刷新页面时调用，校验本地 Token 是否仍有效并同步最新用量。"""
    usage = db.get_user_usage(current_user["id"])
    return {
        "user": current_user,
        "usage": usage,
    }


# ==================== 会话管理接口（强制 user_id 隔离） ====================


@app.get("/api/sessions", summary="获取或搜索当前用户的历史会话列表")
async def list_sessions(
    q: str = "",
    current_user: dict = Depends(auth.get_current_user),
):
    """按最近活跃时间倒序返回当前用户的历史会话；传入 q 时同时匹配标题与聊天正文。"""
    keyword = q.strip()
    if keyword:
        return {"sessions": db.search_sessions(user_id=current_user["id"], keyword=keyword)}
    return {"sessions": db.list_sessions(user_id=current_user["id"])}


@app.delete("/api/sessions/{session_id}", summary="删除当前用户的指定会话")
async def delete_session(
    session_id: str,
    current_user: dict = Depends(auth.get_current_user),
):
    """删除会话及其关联的所有历史消息（仅允许删除自己的会话）。"""
    deleted = db.delete_session(session_id=session_id, user_id=current_user["id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return {"deleted": True, "id": session_id}


@app.get("/api/sessions/{session_id}/messages", summary="获取当前用户指定会话的历史消息")
async def get_session_messages(
    session_id: str,
    current_user: dict = Depends(auth.get_current_user),
):
    """前端切换左侧历史会话时调用，校验归属后加载聊天记录及引用来源。"""
    session = db.get_session(session_id=session_id, user_id=current_user["id"])
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    messages = db.get_messages(session_id)
    return {"session": session, "messages": messages}


# ==================== 知识库文档管理接口（强制 user_id 隔离） ====================


@app.get("/api/documents", summary="获取当前用户的知识库文档列表")
async def list_documents(current_user: dict = Depends(auth.get_current_user)):
    """返回当前用户已上传并完成向量化的全部文档。"""
    return {"documents": db.list_documents(user_id=current_user["id"])}


@app.post("/api/documents", summary="上传文档并执行切块与向量化入库")
async def upload_document(
    file: UploadFile = File(...),
    current_user: dict = Depends(auth.get_current_user),
):
    """接收 .txt / .md / .pdf 文件 → 解析文字 → 切块 → Gemini Embedding → 存入当前用户名下。"""
    filename = file.filename or "untitled.txt"
    raw_bytes = await file.read()
    try:
        doc = await rag.ingest_document(
            user_id=current_user["id"],
            filename=filename,
            raw_bytes=raw_bytes,
        )
        return doc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"向量化或入库失败: {exc}")


@app.delete("/api/documents/{doc_id}", summary="删除当前用户的知识库文档")
async def delete_document(
    doc_id: str,
    current_user: dict = Depends(auth.get_current_user),
):
    """删除文档（仅允许删除自己的文档，外键级联清空对应切片与向量）。"""
    deleted = db.delete_document(doc_id=doc_id, user_id=current_user["id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    return {"deleted": True, "id": doc_id}


# ==================== 多工具执行辅助函数（RAG 隔离 + 联网搜索/读网页） ====================


async def _execute_agent_tool(
    user_id: str,
    fn_name: str,
    raw_args: str,
) -> tuple[str, list[dict]]:
    """执行单个 Agent 工具，返回 (给模型看的文本结果, 命中的结构化引用列表)。"""
    try:
        args = json.loads(raw_args) if raw_args.strip() else {}
    except json.JSONDecodeError:
        args = {}

    if fn_name == "list_documents":
        docs = db.list_documents(user_id=user_id)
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

        hits = await rag.hybrid_search(user_id=user_id, query=query, top_k=top_k)
        if not hits:
            return f"在知识库中未检索到与“{query}”高度相关的片段。", []

        formatted = []
        enriched_hits: list[dict] = []
        for idx, hit in enumerate(hits, start=1):
            enriched = {"type": "doc", **hit}
            enriched_hits.append(enriched)
            formatted.append(
                f"[{idx}] 来源：{hit['filename']} #片段{hit['chunk_index']} "
                f"(语义相似度 {hit['vector_score']:.2f}, 关键词分 {hit['keyword_score']:.2f})\n"
                f"{hit['content']}"
            )
        return "\n\n---\n\n".join(formatted), enriched_hits

    if fn_name == "web_search":
        query = str(args.get("query", "")).strip()
        if not query:
            return "搜索失败：未提供有效的搜索关键词。", []

        raw_max = args.get("max_results", 5)
        max_results = max(1, min(6, int(raw_max))) if isinstance(raw_max, int) else 5

        results = await web_tools.web_search(query=query, max_results=max_results)
        if not results:
            return f"未搜索到与“{query}”相关的公开网页结果。", []

        formatted = []
        for idx, item in enumerate(results, start=1):
            formatted.append(
                f"[{idx}] 标题：{item['title']}\n"
                f"链接：{item['url']}\n"
                f"摘要：{item['content']}"
            )
        return "\n\n---\n\n".join(formatted), results

    if fn_name == "fetch_webpage":
        url = str(args.get("url", "")).strip()
        if not url:
            return "读取失败：未提供有效的网页链接。", []

        page = await web_tools.fetch_webpage(url=url)
        preview = page["content"][:320] + ("..." if len(page["content"]) > 320 else "")
        source_card = {
            "type": "web",
            "title": page["title"],
            "url": page["url"],
            "content": preview,
        }
        return (
            f"网页标题：{page['title']}\n"
            f"网页链接：{page['url']}\n\n"
            f"正文内容：\n{page['content']}"
        ), [source_card]

    return f"未知工具：{fn_name}", []


# ==================== 流式多轮对话 + Agentic RAG + Token 统计 ====================


@app.post("/api/chat", summary="流式多轮对话与 Agentic RAG 接口（SSE）")
async def chat_stream(
    req: ChatRequest,
    current_user: dict = Depends(auth.get_current_user),
):
    """校验身份 → 落库用户消息 → 按用户隔离检索知识库 → 流式回复并累加 Token 落库。"""
    user_id = current_user["id"]
    user_message = req.message.strip()
    if not user_message:
        raise HTTPException(status_code=400, detail="消息内容不能为空白字符")

    client, model = get_deepseek_client()

    # 1. 确认（带 user_id 校验防越权）或自动创建所属会话
    if req.session_id:
        session = db.get_session(session_id=req.session_id, user_id=user_id)
        if not session:
            raise HTTPException(status_code=404, detail="指定的会话不存在")
    else:
        session = db.create_session(user_id=user_id)

    session_id = session["id"]

    # 2. 存入用户消息并读取最近历史上下文
    db.add_message(session_id, "user", user_message)
    updated_session = db.get_session(session_id=session_id, user_id=user_id)
    history = db.get_messages(session_id, limit=MAX_HISTORY_MESSAGES)

    # 3. 联网工具始终可用；当当前用户上传了文档时，同时挂载知识库 RAG 工具
    has_docs = len(db.list_documents(user_id=user_id)) > 0
    active_tools = (RAG_TOOLS + WEB_TOOLS) if has_docs else WEB_TOOLS
    system_prompt = RAG_SYSTEM_PROMPT if has_docs else BASE_SYSTEM_PROMPT

    llm_messages: list[dict] = [{"role": "system", "content": system_prompt}] + [
        {"role": msg["role"], "content": msg["content"]} for msg in history
    ]

    async def event_generator() -> AsyncGenerator[str, None]:
        active_stream = None
        chunks: list[str] = []
        sources_map: dict[tuple, dict] = {}
        turn_prompt_tokens = 0
        turn_completion_tokens = 0
        saved_assistant = False

        def get_top_sources() -> list[dict]:
            doc_sources = sorted(
                (item for item in sources_map.values() if item.get("type") != "web"),
                key=lambda item: item.get("score", 0.0),
                reverse=True,
            )
            web_sources = [
                item for item in sources_map.values() if item.get("type") == "web"
            ]
            return (doc_sources + web_sources)[:MAX_DISPLAY_SOURCES]

        def persist_assistant_reply() -> None:
            nonlocal saved_assistant
            if saved_assistant:
                return
            full_reply = "".join(chunks)
            if full_reply or turn_prompt_tokens or turn_completion_tokens:
                saved_sources = get_top_sources() if sources_map else None
                db.add_message(
                    session_id,
                    "assistant",
                    full_reply or "（已停止生成）",
                    sources=saved_sources,
                    prompt_tokens=turn_prompt_tokens,
                    completion_tokens=turn_completion_tokens,
                )
                saved_assistant = True

        try:
            meta_payload = json.dumps({"session": updated_session}, ensure_ascii=False)
            yield f"data: {meta_payload}\n\n"

            for round_idx in range(MAX_TOOL_ROUNDS):
                use_tools = round_idx < MAX_TOOL_ROUNDS - 1
                create_kwargs: dict = {
                    "model": model,
                    "messages": llm_messages,
                    "stream": True,
                    # 阶段 4 新增：要求流式尾帧返回本轮真实 Token 消耗
                    "stream_options": {"include_usage": True},
                }
                if use_tools:
                    create_kwargs["tools"] = active_tools
                    create_kwargs["tool_choice"] = "auto"

                active_stream = await client.chat.completions.create(**create_kwargs)

                round_text_parts: list[str] = []
                tool_calls_acc: dict[int, dict] = {}

                async for chunk in active_stream:
                    # 开启 include_usage 后，最后一帧会带 usage 且 choices 可能为空列表
                    if getattr(chunk, "usage", None) is not None:
                        turn_prompt_tokens += int(
                            getattr(chunk.usage, "prompt_tokens", 0) or 0
                        )
                        turn_completion_tokens += int(
                            getattr(chunk.usage, "completion_tokens", 0) or 0
                        )

                    if not chunk.choices:
                        continue

                    choice = chunk.choices[0]
                    delta = choice.delta

                    if delta.content:
                        round_text_parts.append(delta.content)
                        chunks.append(delta.content)
                        payload = json.dumps(
                            {"content": delta.content}, ensure_ascii=False
                        )
                        yield f"data: {payload}\n\n"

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

                if not tool_calls_acc:
                    break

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

                    detail = ""
                    try:
                        parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                        detail = str(
                            parsed_args.get("query") or parsed_args.get("url") or ""
                        ).strip()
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
                        tool_result, hits = await _execute_agent_tool(
                            user_id=user_id,
                            fn_name=fn_name,
                            raw_args=raw_args,
                        )
                    except Exception as tool_exc:
                        tool_result = f"工具执行失败：{tool_exc}"
                        hits = []

                    for hit in hits:
                        if hit.get("type") == "web":
                            key = ("web", hit.get("url", ""))
                            if key not in sources_map:
                                sources_map[key] = hit
                        else:
                            key = ("doc", hit["doc_id"], hit["chunk_index"])
                            if (
                                key not in sources_map
                                or hit.get("score", 0.0)
                                > sources_map[key].get("score", 0.0)
                            ):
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

            # 正常吐字完毕：先落库记录本轮 Token，再把最新累计用量推给前端实时展示
            persist_assistant_reply()
            usage_payload = json.dumps(
                {
                    "usage": db.get_user_usage(user_id),
                    "turn_usage": {
                        "prompt_tokens": turn_prompt_tokens,
                        "completion_tokens": turn_completion_tokens,
                        "total_tokens": turn_prompt_tokens + turn_completion_tokens,
                    },
                },
                ensure_ascii=False,
            )
            yield f"data: {usage_payload}\n\n"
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

            # 中途点停止或断连时兜底保存已生成的内容与已累计的 Token
            persist_assistant_reply()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # 防止反向代理（如 Nginx/Caddy）缓冲 SSE 导致打字机效果卡顿
            "X-Accel-Buffering": "no",
        },
    )


# ==================== Docker 单容器静态前端托管（仅构建产物存在时自动启用） ====================

STATIC_DIR = Path(
    os.getenv("STATIC_DIR", str(Path(__file__).resolve().parent / "static"))
).resolve()

if (STATIC_DIR / "index.html").is_file():
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        """托管 React SPA 前端；未命中静态文件时统一回退到 index.html。"""
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="接口不存在")

        candidate = (STATIC_DIR / full_path).resolve()
        if (
            full_path
            and candidate.is_relative_to(STATIC_DIR)
            and candidate.is_file()
        ):
            return FileResponse(candidate)
        return FileResponse(STATIC_DIR / "index.html")


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    reload_enabled = os.getenv("RELOAD", "true").lower() == "true"
    uvicorn.run("main:app", host=host, port=port, reload=reload_enabled)
