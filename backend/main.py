"""个人 AI 知识助手 FastAPI 入口：认证、会话、知识库、流式多工具对话与静态前端托管。"""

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

import agent
import auth
import db
import rag

# 重新导出供 evals / tests 兼容引用
MAX_TOOL_ROUNDS = agent.MAX_TOOL_ROUNDS
BASE_SYSTEM_PROMPT = agent.BASE_SYSTEM_PROMPT
RAG_SYSTEM_PROMPT = agent.RAG_SYSTEM_PROMPT
WEB_TOOLS = agent.WEB_TOOLS
RAG_TOOLS = agent.RAG_TOOLS

ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH)
db.init_db()

MAX_HISTORY_MESSAGES = 20
MAX_DISPLAY_SOURCES = 6

app = FastAPI(
    title="个人 AI 知识助手 API",
    description="多用户 JWT 鉴权 + Agentic Hybrid RAG + 联网搜索与网页读取",
    version="0.5.0",
)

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
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    session_id: str | None = Field(default=None)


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

    return AsyncOpenAI(api_key=api_key, base_url=base_url), model


@app.get("/api/health", summary="健康检查")
async def health_check():
    """匿名可访问，供容器与云平台健康探针使用（不暴露密钥值）。"""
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


# ==================== 多用户认证接口 ====================


@app.post("/api/auth/register", summary="注册新账号并签发 JWT")
async def register(req: AuthRequest):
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
    return {"token": token, "user": user, "usage": db.get_user_usage(user["id"])}


@app.post("/api/auth/login", summary="账号密码登录并签发 JWT")
async def login(req: AuthRequest):
    user_record = db.get_user_by_username(req.username)
    if not user_record or not auth.verify_password(
        req.password, user_record["password_hash"]
    ):
        # 不区分“账号不存在”和“密码错”，防止恶意枚举用户名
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
    return {
        "token": token,
        "user": public_user,
        "usage": db.get_user_usage(public_user["id"]),
    }


@app.get("/api/auth/me", summary="获取当前用户信息与累计 Token 消耗")
async def get_me(current_user: dict = Depends(auth.get_current_user)):
    return {"user": current_user, "usage": db.get_user_usage(current_user["id"])}


# ==================== 会话与知识库接口（强制 user_id 隔离） ====================


@app.get("/api/sessions", summary="获取或搜索当前用户的历史会话列表")
async def list_sessions(
    q: str = "",
    current_user: dict = Depends(auth.get_current_user),
):
    keyword = q.strip()
    if keyword:
        return {"sessions": db.search_sessions(user_id=current_user["id"], keyword=keyword)}
    return {"sessions": db.list_sessions(user_id=current_user["id"])}


@app.delete("/api/sessions/{session_id}", summary="删除当前用户的指定会话")
async def delete_session(
    session_id: str,
    current_user: dict = Depends(auth.get_current_user),
):
    if not db.delete_session(session_id=session_id, user_id=current_user["id"]):
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return {"deleted": True, "id": session_id}


@app.get("/api/sessions/{session_id}/messages", summary="获取当前用户指定会话的历史消息")
async def get_session_messages(
    session_id: str,
    current_user: dict = Depends(auth.get_current_user),
):
    session = db.get_session(session_id=session_id, user_id=current_user["id"])
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"session": session, "messages": db.get_messages(session_id)}


@app.get("/api/documents", summary="获取当前用户的知识库文档列表")
async def list_documents(current_user: dict = Depends(auth.get_current_user)):
    return {"documents": db.list_documents(user_id=current_user["id"])}


@app.post("/api/documents", summary="上传文档并执行切块与向量化入库")
async def upload_document(
    file: UploadFile = File(...),
    current_user: dict = Depends(auth.get_current_user),
):
    filename = file.filename or "untitled.txt"
    raw_bytes = await file.read()
    try:
        return await rag.ingest_document(
            user_id=current_user["id"],
            filename=filename,
            raw_bytes=raw_bytes,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"向量化或入库失败: {exc}")


@app.delete("/api/documents/{doc_id}", summary="删除当前用户的知识库文档")
async def delete_document(
    doc_id: str,
    current_user: dict = Depends(auth.get_current_user),
):
    if not db.delete_document(doc_id=doc_id, user_id=current_user["id"]):
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    return {"deleted": True, "id": doc_id}


# ==================== 流式多轮对话 + 多工具 Agent + Token 统计 ====================


@app.post("/api/chat", summary="流式多轮对话与 Agentic RAG 接口（SSE）")
async def chat_stream(
    req: ChatRequest,
    current_user: dict = Depends(auth.get_current_user),
):
    user_id = current_user["id"]
    user_message = req.message.strip()
    if not user_message:
        raise HTTPException(status_code=400, detail="消息内容不能为空白字符")

    client, model = get_deepseek_client()

    if req.session_id:
        session = db.get_session(session_id=req.session_id, user_id=user_id)
        if not session:
            raise HTTPException(status_code=404, detail="指定的会话不存在")
    else:
        session = db.create_session(user_id=user_id)

    session_id = session["id"]
    db.add_message(session_id, "user", user_message)
    updated_session = db.get_session(session_id=session_id, user_id=user_id)
    history = db.get_messages(session_id, limit=MAX_HISTORY_MESSAGES)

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
                db.add_message(
                    session_id,
                    "assistant",
                    full_reply or "（已停止生成）",
                    sources=get_top_sources() if sources_map else None,
                    prompt_tokens=turn_prompt_tokens,
                    completion_tokens=turn_completion_tokens,
                )
                saved_assistant = True

        try:
            yield f"data: {json.dumps({'session': updated_session}, ensure_ascii=False)}\n\n"

            for round_idx in range(MAX_TOOL_ROUNDS):
                use_tools = round_idx < MAX_TOOL_ROUNDS - 1
                create_kwargs: dict = {
                    "model": model,
                    "messages": llm_messages,
                    "stream": True,
                    "stream_options": {"include_usage": True},
                }
                if use_tools:
                    create_kwargs["tools"] = active_tools
                    create_kwargs["tool_choice"] = "auto"

                active_stream = await client.chat.completions.create(**create_kwargs)
                round_text_parts: list[str] = []
                tool_calls_acc: dict[int, dict] = {}

                async for chunk in active_stream:
                    # 开启 include_usage 后，尾帧携带 usage 且 choices 可能为空列表
                    if getattr(chunk, "usage", None) is not None:
                        turn_prompt_tokens += int(getattr(chunk.usage, "prompt_tokens", 0) or 0)
                        turn_completion_tokens += int(getattr(chunk.usage, "completion_tokens", 0) or 0)
                    if not chunk.choices:
                        continue

                    delta = chunk.choices[0].delta
                    if delta.content:
                        round_text_parts.append(delta.content)
                        chunks.append(delta.content)
                        yield f"data: {json.dumps({'content': delta.content}, ensure_ascii=False)}\n\n"

                    if delta.tool_calls:
                        for tc in delta.tool_calls:
                            entry = tool_calls_acc.setdefault(
                                tc.index,
                                {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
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
                        detail = str(parsed_args.get("query") or parsed_args.get("url") or "").strip()
                    except json.JSONDecodeError:
                        pass

                    yield f"data: {json.dumps({'tool_event': {'status': 'calling', 'name': fn_name, 'detail': detail}}, ensure_ascii=False)}\n\n"

                    try:
                        tool_result, hits = await agent.execute_agent_tool(
                            user_id=user_id,
                            fn_name=fn_name,
                            raw_args=raw_args,
                        )
                    except Exception as tool_exc:
                        tool_result, hits = f"工具执行失败：{tool_exc}", []

                    for hit in hits:
                        if hit.get("type") == "web":
                            key = ("web", hit.get("url", ""))
                            sources_map.setdefault(key, hit)
                        else:
                            key = ("doc", hit["doc_id"], hit["chunk_index"])
                            if key not in sources_map or hit.get("score", 0.0) > sources_map[key].get("score", 0.0):
                                sources_map[key] = hit

                    yield f"data: {json.dumps({'tool_event': {'status': 'done', 'name': fn_name, 'detail': detail, 'hits': len(hits)}}, ensure_ascii=False)}\n\n"
                    if sources_map:
                        yield f"data: {json.dumps({'sources': get_top_sources()}, ensure_ascii=False)}\n\n"

                    llm_messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_result})

            persist_assistant_reply()
            usage_payload = {
                "usage": db.get_user_usage(user_id),
                "turn_usage": {
                    "prompt_tokens": turn_prompt_tokens,
                    "completion_tokens": turn_completion_tokens,
                    "total_tokens": turn_prompt_tokens + turn_completion_tokens,
                },
            }
            yield f"data: {json.dumps(usage_payload, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        except Exception as exc:
            yield f"data: {json.dumps({'error': f'调用大模型失败: {exc}'}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        finally:
            if active_stream is not None:
                try:
                    await active_stream.close()
                except Exception:
                    pass
            persist_assistant_reply()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# ==================== Docker 单容器静态前端托管 ====================

STATIC_DIR = Path(
    os.getenv("STATIC_DIR", str(Path(__file__).resolve().parent / "static"))
).resolve()

if (STATIC_DIR / "index.html").is_file():
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        """托管 React SPA 前端，并校验路径防穿越读取敏感文件。"""
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="接口不存在")

        candidate = (STATIC_DIR / full_path).resolve()
        if full_path and candidate.is_relative_to(STATIC_DIR) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(STATIC_DIR / "index.html")


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    reload_enabled = os.getenv("RELOAD", "true").lower() == "true"
    uvicorn.run("main:app", host=host, port=port, reload=reload_enabled)
