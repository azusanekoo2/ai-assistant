"""个人 AI 知识助手 FastAPI 入口：认证、会话、知识库、流式多工具对话与静态前端托管。"""

from contextlib import asynccontextmanager
from typing import Annotated
import os
import sqlite3
from pathlib import Path

import anyio
import uvicorn
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI
from pydantic import BaseModel, Field, SecretStr, StrictBool

import agent
from approval import approval_manager
import auth
import chat_stream
from chat_transport import ChatResponse, close_safely
import db
from mcp_bridge import mcp_manager
import rag
import document_api
import document_store
import document_focus
from document_focus import Focus, MAX_SELECTED_DOCUMENTS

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

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """应用启动时初始化内置与外部 MCP 服务，关闭时优雅回收子进程。"""
    mcp_manager.startup()
    try:
        yield
    finally:
        mcp_manager.shutdown()


app = FastAPI(
    title="个人 AI 知识助手 API",
    description="多用户 JWT 鉴权 + Agentic Hybrid RAG + 联网 + MCP 审批流 + Trace 可观测",
    version="0.6.0",
    lifespan=lifespan,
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
    expose_headers=["Retry-After"],
)


class AuthRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: SecretStr = Field(..., min_length=1, max_length=128)


class RegistrationRequest(AuthRequest):
    invite_code: SecretStr = Field(default=SecretStr(""), max_length=128)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # FastAPI 默认会在错误详情中附带原始输入。认证请求中可能含密码和邀请码。
    if request.scope.get("endpoint") in (register, login):
        return JSONResponse({"detail": "账号信息格式不正确，请检查后重试"}, status_code=422)
    return await request_validation_exception_handler(request, exc)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    session_id: str | None = Field(default=None)
    mode: str = Field(default="fast")
    document_focus: Focus | None = None
    document_ids: list[Annotated[str, Field(min_length=1, max_length=128)]] | None = Field(
        default=None, min_length=1, max_length=MAX_SELECTED_DOCUMENTS
    )


class ApprovalDecisionRequest(BaseModel):
    approved: StrictBool
    reason: str = Field(default="", max_length=200)


def get_deepseek_client() -> tuple[AsyncOpenAI, str]:
    """读取环境变量并创建异步 DeepSeek 客户端。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip()
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-flash").strip()

    if not api_key or "请替换" in api_key:
        raise HTTPException(
            status_code=400,
            detail="尚未配置有效的 DEEPSEEK_API_KEY，请先编辑 backend/.env 文件填入真实密钥并重启后端。",
        )

    return AsyncOpenAI(api_key=api_key, base_url=base_url), model


@app.get("/api/health", summary="健康检查")
def health_check():
    """匿名可访问，供容器与云平台健康探针使用（不暴露密钥值）。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    key_ready = bool(api_key) and ("请替换" not in api_key)
    _, _, embedding_model = rag.get_embedding_config()
    default_model = os.getenv("DEEPSEEK_MODEL", "deepseek-flash").strip() or "deepseek-flash"
    fast_model, _ = chat_stream.resolve_chat_model("fast", default_model)
    deep_model, _ = chat_stream.resolve_chat_model("deep", default_model)
    mode = auth.registration_mode()
    return {
        "status": "ok",
        "registration": "invite" if mode == "single" else mode,
        "key_configured": key_ready,
        "model": fast_model,
        "fast_model": fast_model,
        "deep_model": deep_model,
        "embedding_configured": rag.is_embedding_configured(),
        "keyword_import": True,
        "embedding_model": embedding_model,
        "max_selected_documents": MAX_SELECTED_DOCUMENTS,
        "max_focus_excerpts": document_focus.MAX_EXCERPTS,
        "mcp_tools_count": len(mcp_manager.list_tools_info()),
    }


# ==================== 多用户认证接口 ====================


@app.post("/api/auth/register", summary="注册新账号并签发 JWT")
def register(req: RegistrationRequest):
    first_only = auth.authorize_registration(req.invite_code.get_secret_value())
    try:
        username = auth.validate_username(req.username)
        password = auth.validate_password(req.password.get_secret_value())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if db.get_user_by_username(username):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该用户名已被注册，请换一个用户名",
        )

    password_hash = auth.hash_password(password)
    try:
        user = db.create_user(username=username, password_hash=password_hash, first_only=first_only)
    except db.RegistrationClosed:
        raise HTTPException(status_code=403, detail=auth.REGISTRATION_CLOSED)
    except sqlite3.IntegrityError as exc:
        if exc.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            raise HTTPException(status_code=500, detail="账号创建失败，请稍后重试") from exc
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该用户名已被注册，请换一个用户名",
        )

    token = auth.create_access_token(user_id=user["id"], username=user["username"])
    return {"token": token, "user": user, "usage": db.get_user_usage(user["id"])}


@app.post("/api/auth/login", summary="账号密码登录并签发 JWT")
def login(req: AuthRequest):
    user_record = db.get_user_by_username(req.username)
    if not user_record or not auth.verify_password(
        req.password.get_secret_value(), user_record["password_hash"]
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
def get_me(current_user: dict = Depends(auth.get_current_user)):
    return {"user": current_user, "usage": db.get_user_usage(current_user["id"])}


# ==================== 会话与知识库接口（强制 user_id 隔离） ====================


@app.get("/api/sessions", summary="获取或搜索当前用户的历史会话列表")
def list_sessions(
    q: str = "",
    current_user: dict = Depends(auth.get_current_user),
):
    keyword = q.strip()
    if keyword:
        return {"sessions": db.search_sessions(user_id=current_user["id"], keyword=keyword)}
    return {"sessions": db.list_sessions(user_id=current_user["id"])}


@app.delete("/api/sessions/{session_id}", summary="删除当前用户的指定会话")
def delete_session(
    session_id: str,
    current_user: dict = Depends(auth.get_current_user),
):
    if not db.delete_session(session_id=session_id, user_id=current_user["id"]):
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return {"deleted": True, "id": session_id}


@app.get("/api/sessions/{session_id}/messages", summary="获取当前用户指定会话的历史消息")
def get_session_messages(
    session_id: str,
    current_user: dict = Depends(auth.get_current_user),
    limit: int | None = Query(default=None, ge=1, le=100),
    before_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
    after_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
    around_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
):
    if sum(cursor is not None for cursor in (before_id, after_id, around_id)) > 1:
        raise HTTPException(status_code=400, detail="每次只能指定一个消息位置")
    page = db.message_page(current_user["id"], session_id, limit=limit, before_id=before_id,
                           after_id=after_id, around_id=around_id)
    if page is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return page


app.include_router(document_api.router)


# ==================== MCP 目录与网页审批接口 ====================


@app.get("/api/mcp/tools", summary="列出已挂载的扩展 MCP 工具")
async def list_mcp_tools(_current_user: dict = Depends(auth.get_current_user)):
    return {"tools": mcp_manager.list_tools_info()}


@app.post("/api/approvals/{approval_id}", summary="提交网页端工具审批决定（强校验 user_id 防越权）")
async def resolve_approval(
    approval_id: str,
    req: ApprovalDecisionRequest,
    current_user: dict = Depends(auth.get_current_user),
):
    try:
        return approval_manager.resolve(
            approval_id=approval_id,
            user_id=current_user["id"],
            approved=req.approved,
            reason=req.reason,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


# ==================== 流式多轮对话 + 多工具 Agent + Trace + 审批 ====================


@app.post("/api/chat", summary="流式多轮对话与 Agentic RAG 接口（SSE）")
async def chat_stream_endpoint(
    req: ChatRequest,
    current_user: dict = Depends(auth.get_current_user),
):
    user_id = current_user["id"]
    user_message = req.message.strip()
    if not user_message:
        raise HTTPException(status_code=400, detail="消息内容不能为空白字符")

    session, document_ids, scope, excerpts = await anyio.to_thread.run_sync(_validate_turn, req, user_id)
    client, default_model = get_deepseek_client()
    try:
        model, mode = chat_stream.resolve_chat_model(req.mode, default_model)
        context = await anyio.to_thread.run_sync(
            _save_turn, session, user_id, user_message, document_ids, scope, excerpts,
        )
        events = chat_stream.generate_chat_sse(
            client=client, model=model, mode=mode, user_id=user_id, document_ids=document_ids, **context,
        )
        return ChatResponse(events, client)
    except BaseException:
        await close_safely(client)
        raise


def _validate_turn(req, user_id):
    document_ids = list(dict.fromkeys(req.document_ids)) if req.document_ids is not None else None
    scope = []
    excerpts = None
    if req.document_focus is not None:
        if not document_ids or (isinstance(req.document_focus, document_focus.Chunk) and len(document_ids) != 1):
            raise HTTPException(status_code=400, detail="概览需选择资料，指定片段仅能选择一份资料")
        result = document_focus.read(user_id, document_ids, req.document_focus)
        if result is None:
            raise HTTPException(status_code=404, detail="所选资料或片段不可用，请重新选择")
        scope, excerpts = result
    elif document_ids is not None:
        docs = db.list_documents(user_id, document_ids=document_ids)
        if len(docs) != len(document_ids):
            # 不暴露哪一个 ID 属于其他用户，也不在选择失效时回退到全库。
            raise HTTPException(status_code=404, detail="所选资料不可用，请重新选择")
        scope = [{"id": d["id"], "filename": d["filename"]} for d in docs]

    session = None
    if req.session_id:
        session = db.get_session(session_id=req.session_id, user_id=user_id)
        if not session:
            raise HTTPException(status_code=404, detail="指定的会话不存在")
    return session, document_ids, scope, excerpts


def _save_turn(session, user_id, user_message, document_ids, scope, excerpts):
    if not session:
        session = db.create_session(user_id=user_id)
    session_id = session["id"]
    saved = db.add_message(session_id, "user", user_message, user_id=user_id, document_scope=scope)
    updated_session = db.get_session(session_id=session_id, user_id=user_id)
    if not saved or not updated_session:
        raise HTTPException(status_code=404, detail="指定的会话不存在")
    history = db.get_messages(session_id, limit=MAX_HISTORY_MESSAGES, user_id=user_id, before_id=saved["id"] + 1)
    # 断开的半条回复仅供用户查看，后续对话不能把它当作完整答案。
    history = [msg for msg in history if (msg.get("trace") or {}).get("finish_status") not in ("failed", "stopped")]

    if excerpts:
        active_tools = []
        system_prompt = document_focus.SYSTEM_PROMPT
        history = agent.scoped_history(history, document_ids, focus=scope[0]["focus"])
    elif document_ids is not None:
        active_tools = RAG_TOOLS
        system_prompt = agent.SCOPED_SYSTEM_PROMPT
        history = agent.scoped_history(history, document_ids)
    elif document_store.has_documents(user_id):
        active_tools = RAG_TOOLS + WEB_TOOLS
        system_prompt = RAG_SYSTEM_PROMPT
    else:
        active_tools = WEB_TOOLS
        system_prompt = BASE_SYSTEM_PROMPT

    if not history or history[-1]["id"] != saved["id"]:
        # 并发删除或不完整的历史快照不可转交模型。
        raise HTTPException(status_code=404, detail="指定的会话不存在")
    llm_messages: list[dict] = [{"role": "system", "content": system_prompt}] + [
        {"role": msg["role"], "content": msg["content"]} for msg in history
    ]

    if excerpts:
        llm_messages[-1]["content"] = document_focus.prompt(user_message, excerpts)
    return {
        "selected_sources": excerpts,
        "session_id": session_id, "updated_session": updated_session,
        "llm_messages": llm_messages, "active_tools": active_tools,
        "parent_message_id": saved["id"],
    }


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
