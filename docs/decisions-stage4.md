# 阶段 4 技术选型与设计决策（Stage 4 Decisions）

- **日期**：2026-12-17
- **阶段目标**：多用户登录鉴权 + Token 用量统计 + Docker 单容器打包 + Google Cloud 公网 HTTPS 部署
- **承接前序**：[decisions-tech-stack.md](file:///d:/projects/ai-assistant/docs/decisions-tech-stack.md)（FastAPI + React/Vite + SQLite + Agentic Hybrid RAG）

## 最终选定方案

| 模块 | 选定技术 | 核心理由 |
| :--- | :--- | :--- |
| **密码存储** | `bcrypt`（直接调用官方库） | 工业标准加盐单向哈希；避开已停更的 `passlib` 在 Python 3.13 下的兼容性问题，代码直观 |
| **身份鉴权** | `PyJWT`（HS256，7 天有效期）+ `Authorization: Bearer` | FastAPI 官方推荐的轻量 JWT 库；同源与本地代理均无 Cookie 跨域陷阱，且支持 `/docs` 直接调试 |
| **数据隔离** | SQLite `users` 表 + `sessions`/`documents` 绑定 `user_id` + `WAL` 模式 | 全链路按 `user_id` 过滤防越权（IDOR），老数据自动认领给首位注册用户，WAL 防止并发写锁 |
| **Token 统计** | DeepSeek `stream_options={"include_usage": true}` + `messages` 表记录 | 零额外接口调用，完整累加多轮 Agentic RAG 工具调用消耗，侧边栏实时展示 |
| **容器打包** | 单容器多阶段 `Dockerfile`（`node:22-alpine` 构建前端 → `python:3.13-slim` 跑 FastAPI 托管 API 与静态页） | 天然同源免 CORS、镜像精简、通过 `DB_PATH` + Volume 持久化 `chat.db` |
| **公网部署** | Google Cloud `Compute Engine (e2-micro)` + Docker Compose + Caddy（`IP.sslip.io` 自动 HTTPS） | 充分利用 Google One AI Pro 每月 10 美元 GCP 信用额度与 Always Free 免费层；30 GB 真硬盘直挂 SQLite；Google 内网直连 Gemini Embedding API |

## 明确暂不引入的组件（KISS 原则）

- **注册邀请码 / 内存限流**：当前定位为学习实战与小范围自用，主人确认暂不引入，保持鉴权链路极简。
- **PostgreSQL / Redis / 独立 Nginx 容器**：单容器 + SQLite WAL 足以支撑几十人并发，避免过度工程化。
- **Render 免费版 / Hugging Face Spaces**：Render 免费版不支持持久化磁盘（重启清库）；HF Spaces 原生持久化磁盘已停用改用对象存储 Bucket，不适合直接挂载 SQLite。
