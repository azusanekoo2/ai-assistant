"""个人 AI 知识助手 FastAPI 入口：认证、会话、知识库、流式多工具对话与静态前端托管。"""

from contextlib import asynccontextmanager
import os
import sqlite3
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

import agent
from approval import approval_manager
import auth
import chat_stream
import db
from mcp_bridge import mcp_manager
import rag
import upload_index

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
    password: str = Field(..., min_length=1, max_length=128)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    session_id: str | None = Field(default=None)
    mode: str = Field(default="fast")


class ApprovalDecisionRequest(BaseModel):
    approved: bool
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
async def health_check():
    """匿名可访问，供容器与云平台健康探针使用（不暴露密钥值）。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    key_ready = bool(api_key) and ("请替换" not in api_key)
    _, _, embedding_model = rag.get_embedding_config()
    default_model = os.getenv("DEEPSEEK_MODEL", "deepseek-flash").strip() or "deepseek-flash"
    fast_model, _ = chat_stream.resolve_chat_model("fast", default_model)
    deep_model, _ = chat_stream.resolve_chat_model("deep", default_model)
    return {
        "status": "ok",
        "key_configured": key_ready,
        "model": fast_model,
        "fast_model": fast_model,
        "deep_model": deep_model,
        "embedding_configured": rag.is_embedding_configured(),
        "embedding_model": embedding_model,
        "mcp_tools_count": len(mcp_manager.list_tools_info()),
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
    raw_bytes = await file.read(rag.MAX_FILE_SIZE + 1)
    try:
        return await rag.ingest_document(
            user_id=current_user["id"],
            filename=filename,
            raw_bytes=raw_bytes,
        )
    except rag.UploadBusy as exc:
        payload = {"detail": str(exc)}
        if exc.upload_id:
            payload.update(status="pending", upload_id=exc.upload_id)
        return JSONResponse(payload, status_code=409, headers=_upload_headers(pending=True))
    except rag.InvalidEmbedding as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        # SDK 原始错误可能带密钥或请求正文。
        raise HTTPException(status_code=502, detail="文档处理失败，请稍后重试") from None


def _upload_headers(*, pending: bool):
    headers = {"Cache-Control": "no-store"}
    if pending:
        headers["Retry-After"] = str(upload_index.RETRY_SECONDS)
    return headers


@app.get("/api/documents/uploads/{upload_id}", summary="查询本账号内的重复上传进度")
def upload_status(upload_id: str, current_user: dict = Depends(auth.get_current_user)):
    with db.get_conn() as conn:
        result = upload_index.get_status(conn, current_user["id"], upload_id)
    if not result:
        raise HTTPException(status_code=404, detail="任务已结束或不存在", headers=_upload_headers(pending=False))
    return JSONResponse(result, headers=_upload_headers(pending=result["status"] == "pending"))


@app.delete("/api/documents/{doc_id}", summary="删除当前用户的知识库文档")
async def delete_document(
    doc_id: str,
    current_user: dict = Depends(auth.get_current_user),
):
    if not db.delete_document(doc_id=doc_id, user_id=current_user["id"]):
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    return {"deleted": True, "id": doc_id}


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

    client, default_model = get_deepseek_client()
    model, mode = chat_stream.resolve_chat_model(req.mode, default_model)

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

    return StreamingResponse(
        chat_stream.generate_chat_sse(
            client=client,
            model=model,
            mode=mode,
            user_id=user_id,
            session_id=session_id,
            updated_session=updated_session,
            llm_messages=llm_messages,
            active_tools=active_tools,
        ),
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
