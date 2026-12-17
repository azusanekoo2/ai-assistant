"""个人 AI 知识助手 - 阶段 2：SQLite 持久化 + 多轮记忆 + 会话管理 API。"""

import json
import os
from pathlib import Path
from typing import AsyncGenerator

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

import db

# 1. 加载本地 .env 密钥配置
ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH)

# 2. 启动时自动初始化 SQLite 表结构（表已存在则跳过）
db.init_db()

# 每次发给大模型的最大历史消息条数（约 10 轮问答，防止上下文过长爆 Token）
MAX_HISTORY_MESSAGES = 20
SYSTEM_PROMPT = "你是一个简洁、耐心、乐于助人的 AI 助手，请使用中文回答。"

app = FastAPI(
    title="个人 AI 知识助手 API",
    description="阶段 2：SQLite 会话持久化 + 多轮上下文记忆 + SSE 流式输出",
    version="0.2.0",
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
    """检查后端运行状态与 Key 配置状态。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    key_ready = bool(api_key) and ("请替换" not in api_key)
    return {
        "status": "ok",
        "key_configured": key_ready,
        "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
    }


# ==================== 会话管理接口（标准 RESTful CRUD） ====================


@app.get("/api/sessions", summary="获取历史会话列表")
async def list_sessions():
    """按最近活跃时间倒序返回所有历史会话，渲染左侧边栏。"""
    return {"sessions": db.list_sessions()}


@app.delete("/api/sessions/{session_id}", summary="删除指定会话")
async def delete_session(session_id: str):
    """删除会话及其关联的所有历史消息（由数据库外键 ON DELETE CASCADE 自动级联清理）。"""
    deleted = db.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return {"deleted": True, "id": session_id}


@app.get("/api/sessions/{session_id}/messages", summary="获取指定会话的历史消息")
async def get_session_messages(session_id: str):
    """前端切换左侧历史会话时调用，加载该会话的全部聊天记录。"""
    session = db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    messages = db.get_messages(session_id)
    return {"session": session, "messages": messages}


# ==================== 流式多轮对话接口（SSE + 自动落库） ====================


@app.post("/api/chat", summary="流式多轮对话接口（SSE）")
async def chat_stream(req: ChatRequest):
    """接收用户消息 → 存入数据库 → 拼接最近 20 条历史上下文发给 DeepSeek → 流式推送并落库。"""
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

    # 2. 先把用户这条消息存入数据库（首条消息自动生成会话标题）
    db.add_message(session_id, "user", user_message)
    updated_session = db.get_session(session_id)

    # 3. 从数据库查出最近 N 条历史消息，拼成多轮上下文发给大模型
    history = db.get_messages(session_id, limit=MAX_HISTORY_MESSAGES)
    llm_messages = [{"role": "system", "content": SYSTEM_PROMPT}] + [
        {"role": msg["role"], "content": msg["content"]} for msg in history
    ]

    async def event_generator() -> AsyncGenerator[str, None]:
        stream = None
        chunks: list[str] = []
        try:
            # 先推送一次最新会话元信息，方便前端立刻同步左侧栏标题与新建的 session_id
            meta_payload = json.dumps({"session": updated_session}, ensure_ascii=False)
            yield f"data: {meta_payload}\n\n"

            stream = await client.chat.completions.create(
                model=model,
                messages=llm_messages,
                stream=True,
            )

            async for chunk in stream:
                delta = chunk.choices[0].delta.content
                if delta:
                    # 右手攒在内存里准备落库，左手立刻通过 SSE 推给前端
                    chunks.append(delta)
                    payload = json.dumps({"content": delta}, ensure_ascii=False)
                    yield f"data: {payload}\n\n"

            yield "data: [DONE]\n\n"

        except Exception as exc:
            error_payload = json.dumps(
                {"error": f"调用大模型失败: {exc}"},
                ensure_ascii=False,
            )
            yield f"data: {error_payload}\n\n"
            yield "data: [DONE]\n\n"

        finally:
            # 1. 主动挂断与 DeepSeek 的流式连接（即使用户半路点“停止”，也不多花一分钱 Token）
            if stream is not None:
                try:
                    await stream.close()
                except Exception:
                    pass

            # 2. 无论正常吐完还是中途被停止，只要已经攒到内容，就一次性存入数据库
            full_reply = "".join(chunks)
            if full_reply:
                db.add_message(session_id, "assistant", full_reply)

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
