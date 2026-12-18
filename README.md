# 个人 AI 知识助手与 Agent 工作台

一个从零开始、分 4 个阶段渐进式迭代的 AI 全栈学习与实战项目。

## 技术栈
- **后端**：Python 3.13 + FastAPI + `AsyncOpenAI` (DeepSeek API) + `bcrypt` + `PyJWT`
- **前端**：React 19 + Vite + Tailwind CSS v4
- **数据库**：SQLite（WAL 并发模式，支持多用户隔离、向量检索与 Token 统计）
- **容器与部署**：Docker 多阶段单容器构建 + Caddy 自动 HTTPS（支持 Google Cloud `e2-micro` 部署）

## 项目进度（全部 4 阶段已完成）
- [x] **阶段 1**：极简流式 AI 聊天室（FastAPI 异步 SSE + React 前端）
- [x] **阶段 2**：SQLite 数据库持久化、左侧历史会话栏与多轮对话记忆
- [x] **阶段 3**：Agentic Hybrid RAG 个人文档知识库（Gemini Embedding + 混合检索 + 原文引用卡片）
- [x] **阶段 4**：多用户 JWT 登录鉴权、Token 用量统计、Docker 单容器打包与公网 HTTPS 部署方案

## 相关设计文档
- [初始技术选型记录](file:///d:/projects/ai-assistant/docs/decisions-tech-stack.md)
- [阶段 4 架构与部署决策](file:///d:/projects/ai-assistant/docs/decisions-stage4.md)
- [Google Cloud (GCP) 公网 HTTPS 部署手册](file:///d:/projects/ai-assistant/docs/deploy-gcp.md)

## 本地开发启动说明（Git Bash）

### 1. 配置后端环境变量
复制 `backend/.env.example` 为 `backend/.env`，填入 `DEEPSEEK_API_KEY`、`EMBEDDING_API_KEY` 与随机 `JWT_SECRET_KEY`（`.env` 已被 `.gitignore` 屏蔽，不会提交到 Git）。

### 2. 启动后端服务（终端窗口 1）
```bash
cd /d/projects/ai-assistant/backend
source venv/Scripts/activate
python main.py
```
- 后端地址：`http://127.0.0.1:8000`
- 接口调试页：`http://127.0.0.1:8000/docs`
- 修改后端代码或 `.env` 后，按 `Ctrl + C` 停止并重新执行 `python main.py` 即可重启。

### 3. 启动前端服务（终端窗口 2）
```bash
cd /d/projects/ai-assistant/frontend
npm run dev
```
- 前端地址：`http://localhost:5173`（已通过 `vite.config.js` 自动将 `/api` 代理至后端 8000 端口）

## Docker 单容器本地一键启动

确保本机已安装并启动 Docker Desktop 后，在项目根目录执行：
```bash
cd /d/projects/ai-assistant
docker compose up --build
```
- 浏览器直接访问：`http://127.0.0.1:8000`（前后端已合并同源托管）
- 数据库持久化保存在 `./data/chat.db`，重建容器不丢数据。
