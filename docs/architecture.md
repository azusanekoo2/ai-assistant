# 系统架构设计（Architecture）

本项目是一个从零构建、零重型黑盒框架的 AI 全栈应用，采用 **前后端分离开发 + 单容器多阶段构建交付 + Caddy 自动 HTTPS** 的轻量生产架构。

## 1. 系统全景架构图

```mermaid
flowchart TB
    User["用户端（电脑 / 手机浏览器）<br/>React 19 + Vite + Tailwind v4 + Markdown 高亮"]

    subgraph Cloud["云服务器（GCP Compute Engine · Ubuntu 24.04 · Docker Compose）"]
        Caddy["Caddy 2 反向代理网关<br/>80/443 · Let's Encrypt 自动 HTTPS · flush_interval -1"]

        subgraph App["Docker 单容器（ai-assistant-app · Python 3.13 + Uvicorn 异步）"]
            Static["静态前端托管<br/>/ 与 /assets（防路径穿越校验）"]
            Auth["多用户认证门禁 auth.py<br/>bcrypt 加盐哈希 · PyJWT 7天通行证"]
            Core["核心对话引擎 main.py<br/>SSE 流式 · 多工具循环 · Token 累加记账"]
            RAG["Hybrid RAG 引擎 rag.py<br/>文本/PDF 解析 · 滑动窗口切块 · 向量+关键词 RRF"]
            Web["联网工具 web_tools.py<br/>ddgs 搜索 · httpx 网页抓取 · SSRF 内网拦截"]
        end

        Volume[("宿主机持久化数据卷<br/>./data/chat.db<br/>SQLite WAL 模式 + busy_timeout=5000")]
    end

    DeepSeek["DeepSeek Chat API<br/>对话推理 · Tool Calling · include_usage"]
    Gemini["Google Gemini API<br/>gemini-embedding-001 文档/查询向量化"]
    Internet["公网网页 / DuckDuckGo"]

    User <-->|"HTTPS · Bearer JWT · SSE"| Caddy
    Caddy <-->|"Docker 内网 :8000"| Static
    Caddy <-->|"Docker 内网 /api/*"| Auth
    Auth --> Core
    Core --> RAG
    Core --> Web
    Auth <--> Volume
    Core <--> Volume
    RAG <--> Volume
    Core <-->|"AsyncOpenAI"| DeepSeek
    RAG <-->|"OpenAI 兼容 Embedding"| Gemini
    Web <-->|"公网 IP 校验放行"| Internet
```

## 2. 数据库 ER 关系与多用户隔离

所有业务查询与向量切片检索均在 SQL 层强制绑定 `WHERE user_id = ?`，并通过外键 `ON DELETE CASCADE` 保证删除会话或文档时自动清理关联记录。

```mermaid
erDiagram
    users ||--o{ sessions : "拥有"
    users ||--o{ documents : "拥有"
    sessions ||--o{ messages : "包含(级联删除)"
    documents ||--o{ doc_chunks : "切片(级联删除)"

    users {
        TEXT id PK
        TEXT username UK
        TEXT password_hash
        TEXT created_at
    }
    sessions {
        TEXT id PK
        TEXT user_id FK
        TEXT title
        TEXT created_at
        TEXT updated_at
    }
    messages {
        INTEGER id PK
        TEXT session_id FK
        TEXT role
        TEXT content
        TEXT sources_json
        INTEGER prompt_tokens
        INTEGER completion_tokens
        TEXT created_at
    }
    documents {
        TEXT id PK
        TEXT user_id FK
        TEXT filename
        INTEGER file_size
        INTEGER chunk_count
        TEXT embedding_model
        TEXT created_at
    }
    doc_chunks {
        INTEGER id PK
        TEXT doc_id FK
        INTEGER chunk_index
        TEXT content
        BLOB embedding
    }
```

## 3. 核心安全与工程设计亮点

| 维度 | 具体实现 | 解决的问题 |
| :--- | :--- | :--- |
| **密码安全** | `bcrypt` 随机加盐单向哈希 + 登录统一模糊报错 | 防止数据库泄露导致密码明文暴露，以及枚举用户名撞库 |
| **越权防护 (IDOR)** | `Depends(get_current_user)` + 全链路 `WHERE user_id = ?` | 杜绝跨用户查看/删除会话，以及 RAG 搜出他人私有笔记 |
| **SSRF 防护** | DNS 解析校验全量 IP 为公网地址 + 重定向逐跳重验 | 防止公网用户诱导 `fetch_webpage` 探测本机或云主机元数据 (`169.254.169.254`) |
| **静态托管安全** | `Path.resolve()` + `is_relative_to(STATIC_DIR)` | 阻断 `../../.env` 路径穿越读取敏感文件 |
| **并发与持久化** | SQLite `WAL` 模式 + `busy_timeout = 5000` + Docker Volume | 多用户并发读写不撞锁，升级重建容器不丢数据 |
| **流式体验** | FastAPI `X-Accel-Buffering: no` + Caddy `flush_interval -1` | 禁用反向代理缓冲，保证公网 HTTPS 下打字机实时吐字 |
