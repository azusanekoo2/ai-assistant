# 个人 AI 知识助手与 Agent 工作台

一个从零开始、分 4 个阶段渐进式迭代的 AI 全栈学习与实战项目。

## 技术栈
- **后端**：Python 3.13 + FastAPI + `AsyncOpenAI` (DeepSeek API)
- **前端**：React 19 + Vite + Tailwind CSS v4
- **数据库**：SQLite（阶段 2 引入）

## 当前进度
- [x] **阶段 1**：极简流式 AI 聊天室（FastAPI 异步 SSE + React 前端）
- [x] **阶段 2**：SQLite 数据库持久化、左侧历史会话栏与多轮对话记忆
- [x] **阶段 3**：Agentic Hybrid RAG 个人文档知识库（Gemini Embedding + 混合检索 + 原文引用卡片）
- [ ] **阶段 4**：登录鉴权与公网部署

## 本地启动说明（Git Bash）

### 1. 配置后端环境变量
编辑 `backend/.env`，将 `DEEPSEEK_API_KEY` 替换为你的真实密钥（该文件已被 `.gitignore` 屏蔽，不会提交到 Git）。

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
- 前端地址：`http://localhost:5173`
- Vite 自带热更新，修改前端代码保存后浏览器自动刷新。
