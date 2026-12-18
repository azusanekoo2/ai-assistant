# 个人 AI 知识助手与多工具 Agent 工作台

一个从零开始、不依赖重型黑盒框架的 AI 全栈实战项目。集成了 **流式多轮对话、私有知识库混合检索（Agentic Hybrid RAG）、自主联网搜索与网页精读、Markdown 代码高亮、多用户 JWT 数据隔离、Token 用量统计**，并提供 **Docker 单容器 + Caddy 自动 HTTPS** 一键部署方案。

## 核心特性

- **流式交互与 Markdown 高亮**：FastAPI 异步 SSE 逐字输出，前端支持 GFM 表格、语法高亮代码块与一键复制。
- **Agentic Hybrid RAG（私有知识库）**：支持上传 `.md` / `.txt` / `.pdf`，纯 Python + NumPy 实现段落优先滑动窗口切块、Gemini 向量余弦相似度 + 中文 2-gram 关键词 + RRF 融合排序，附可展开核对的原文引用卡片。
- **自主联网与网页精读**：内置免费免 Key 的 `web_search`（DuckDuckGo）与 `fetch_webpage` 工具，带 **SSRF 公网 IP 校验与重定向逐跳防绕过**，支持可点击外链引用卡片。
- **多用户鉴权与 Token 记账**：`bcrypt` 加盐密码存储 + `PyJWT` 7 天通行证，全链路 `user_id` 数据隔离，实时累加多轮工具调用的真实 Token 消耗。
- **轻量生产级部署**：SQLite `WAL` 并发模式 + 多阶段 `Dockerfile` 单容器托管前后端 + Caddy 自动申请/续期 Let's Encrypt HTTPS 证书。

## 系统架构

```mermaid
flowchart LR
    Browser["浏览器 / 手机<br/>React 19 + Markdown"] <-->|"HTTPS · Bearer JWT · SSE"| Caddy["Caddy 2<br/>自动 HTTPS · 零缓冲"]
    Caddy <--> App["Docker 单容器 :8000<br/>FastAPI + 静态前端托管"]
    App <--> DB[("SQLite WAL<br/>./data/chat.db")]
    App <--> LLM["DeepSeek API<br/>对话 · Tool Calling"]
    App <--> Emb["Gemini Embedding API<br/>语义向量化"]
    App <--> Web["DuckDuckGo / 公网网页<br/>SSRF 安全校验"]
```

完整架构图、数据库 ER 关系与安全设计见：[docs/architecture.md](docs/architecture.md)。

## 技术栈

- **后端**：Python 3.13 · FastAPI · Uvicorn · `AsyncOpenAI` · `bcrypt` · `PyJWT` · `pypdf` · `NumPy` · `ddgs` · `httpx` · `BeautifulSoup4`
- **前端**：React 19 · Vite · Tailwind CSS v4 · `react-markdown` · `remark-gfm` · `rehype-highlight` · `lucide-react`
- **数据库与部署**：SQLite（WAL 模式）· Docker 多阶段构建 · Docker Compose · Caddy 2

## 演进历程

- [x] **阶段 1**：极简流式 AI 聊天室（FastAPI 异步 SSE + React 前端）
- [x] **阶段 2**：SQLite 会话持久化、左侧历史会话栏与多轮对话记忆
- [x] **阶段 3**：Agentic Hybrid RAG 个人文档知识库与原文引用卡片
- [x] **阶段 4**：多用户 JWT 鉴权、Token 用量统计、Docker 单容器打包与 GCP 公网 HTTPS 上线
- [x] **阶段 5**：Markdown 代码高亮一键复制、联网搜索与网页精读（防 SSRF）、架构文档与开源整理

## 快速开始

### 1. 配置环境变量
```bash
cp backend/.env.example backend/.env
```
编辑 `backend/.env`，填入你的 `DEEPSEEK_API_KEY`、`EMBEDDING_API_KEY`（Gemini 或其他 OpenAI 兼容向量端点）以及至少 32 位的随机 `JWT_SECRET_KEY`。

### 2. 本地开发运行

**启动后端（终端 1）**：
```bash
cd backend
python -m venv venv
source venv/Scripts/activate   # Windows Git Bash；Linux/macOS 为 source venv/bin/activate
pip install -r requirements.txt
python main.py
```

**启动前端（终端 2）**：
```bash
cd frontend
npm install
npm run dev
```
访问 `http://localhost:5173`（Vite 已自动将 `/api` 代理至 `http://127.0.0.1:8000`）。

### 3. Docker 单容器一键运行
```bash
docker compose up -d --build
```
浏览器直接访问 `http://127.0.0.1:8000`（前后端同源托管，数据库持久化于 `./data/chat.db`）。

### 4. 公网自动 HTTPS 部署
详见保姆级部署手册：[docs/deploy-gcp.md](docs/deploy-gcp.md)（支持通过 `deploy/server_setup.sh <公网IP>` 一键完成 Swap、Docker 与 Caddy 自动 HTTPS 配置）。

## 项目文档
- [系统架构与安全设计](docs/architecture.md)
- [初始技术选型决策](docs/decisions-tech-stack.md)
- [阶段 4 鉴权与容器化决策](docs/decisions-stage4.md)
- [Google Cloud 公网 HTTPS 部署手册](docs/deploy-gcp.md)
