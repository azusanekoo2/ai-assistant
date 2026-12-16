"""个人 AI 知识助手 - 阶段 1：极简流式后端服务（FastAPI + DeepSeek）。"""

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

# 1. 从同目录的 .env 文件加载环境变量（安全第一课：密钥绝不写死在代码里）
ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_PATH)

app = FastAPI(
    title="个人 AI 知识助手 API",
    description="阶段 1：打通 FastAPI 异步接口与 DeepSeek SSE 流式输出",
    version="0.1.0",
)

# 2. 配置 CORS（跨域资源共享）
# 浏览器默认禁止 5173 端口的前端访问 8000 端口的后端，这里显式放行本地前端地址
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
    """前端发给后端的聊天请求体格式（FastAPI 会自动校验字段和类型）。"""

    message: str = Field(..., min_length=1, description="用户输入的问题内容")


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

    # 使用 AsyncOpenAI（异步客户端）：等待模型思考时不会卡住其他用户的请求
    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    return client, model


@app.get("/api/health", summary="健康检查")
async def health_check():
    """检查后端是否正常运行，以及是否已配置 API Key（绝不返回真实 Key）。"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    key_ready = bool(api_key) and ("请替换" not in api_key)
    return {
        "status": "ok",
        "key_configured": key_ready,
        "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
    }


@app.post("/api/chat", summary="流式对话接口（SSE）")
async def chat_stream(req: ChatRequest):
    """接收用户消息，调用 DeepSeek 流式接口，通过 SSE 逐字推送给前端。"""
    client, model = get_deepseek_client()

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            # stream=True 让 DeepSeek 边生成边吐字，而不是全部写完再一次返回
            stream = await client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": "你是一个简洁、耐心、乐于助人的 AI 助手，请使用中文回答。",
                    },
                    {"role": "user", "content": req.message},
                ],
                stream=True,
            )

            # 异步循环：每收到模型吐出的一小段文字，立刻按 SSE 格式推出去
            async for chunk in stream:
                delta = chunk.choices[0].delta.content
                if delta:
                    payload = json.dumps({"content": delta}, ensure_ascii=False)
                    # SSE 协议规定：每条消息以 "data: " 开头，以两个换行符 "\n\n" 结尾
                    yield f"data: {payload}\n\n"

            # 发送结束信号，告诉前端“本轮回答已全部吐完”
            yield "data: [DONE]\n\n"

        except Exception as exc:
            error_payload = json.dumps(
                {"error": f"调用大模型失败: {exc}"},
                ensure_ascii=False,
            )
            yield f"data: {error_payload}\n\n"
            yield "data: [DONE]\n\n"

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
