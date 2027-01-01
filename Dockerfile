# ==================== 阶段 1：构建 React 前端静态产物 ====================
FROM node:22-alpine AS frontend-builder

WORKDIR /frontend

# 先拷贝依赖声明以充分利用 Docker 构建缓存（默认使用国内镜像加速，海外构建可通过 --build-arg 覆盖）
ARG NPM_REGISTRY=https://registry.npmmirror.com
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --registry=${NPM_REGISTRY}

# 拷贝前端源码并打包到 /frontend/dist
COPY frontend/ ./
RUN npm run build


# ==================== 阶段 2：轻量 Python 运行时（API + 托管静态页） ====================
FROM python:3.13-slim AS runtime

LABEL org.opencontainers.image.source="https://github.com/azusanekoo2/ai-assistant"

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/app/data/chat.db \
    STATIC_DIR=/app/static

# 安装后端 Python 依赖（默认使用清华镜像 + 120s 超时防 numpy 大索引超时，海外构建可通过 --build-arg 覆盖）
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --default-timeout=120 --retries 5 -i ${PIP_INDEX_URL} -r requirements.txt

# 仅拷贝后端源码文件，严防把本地 .env 或本地 chat.db 打进镜像
COPY backend/agent.py backend/api_privacy.py backend/approval.py backend/auth.py \
     backend/bookmark_api.py backend/bookmark_export.py backend/bookmark_store.py \
     backend/builtin_mcp_server.py backend/chat_stream.py backend/chat_transport.py backend/chunking.py backend/completion_round.py backend/db.py \
     backend/document_api.py backend/document_comparison.py backend/document_focus.py backend/document_groups.py \
     backend/document_listing.py backend/document_store.py backend/import_review.py backend/library_api.py backend/main.py \
     backend/mcp_bridge.py backend/pdf_origin.py backend/private_download.py backend/rag.py backend/retrieval.py \
     backend/semantic_index.py backend/session_api.py backend/session_export.py backend/session_listing.py backend/session_store.py backend/storage.py backend/text_decoding.py backend/trace_util.py backend/upload_index.py backend/upload_transport.py \
     backend/vector_data.py backend/web_tools.py backend/word_text.py ./

# 拷贝阶段 1 构建好的前端静态文件，由 FastAPI 同源托管
COPY --from=frontend-builder /frontend/dist ./static

# 创建数据卷挂载目录，用于持久化保存 SQLite 数据库（chat.db）
RUN mkdir -p /app/data

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

# 使用单 worker 配合 FastAPI 异步协程：既支持多用户并发流式对话，又避免多进程写 SQLite 冲突
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
