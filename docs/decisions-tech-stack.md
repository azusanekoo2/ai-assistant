# 技术选型决策记录（Tech Stack Decisions）

- **日期**：2026-12-15
- **项目定位**：个人 AI 知识助手与 Agent 工作台（系统学习 AI 全栈开发的渐进式实战项目）
- **带教模式**：结对边做边学

## 最终选定方案：方案 A（Python FastAPI + React/Vite + SQLite）

| 层级 | 技术选型 | 选型理由 |
| :--- | :--- | :--- |
| **后端框架** | Python + FastAPI + Uvicorn | 开发者具备 Python 基础；Python 是 AI/Agent/文档处理生态主场；FastAPI 原生支持异步与 SSE 流式传输，自带 `/docs` 接口调试页 |
| **大模型接入** | OpenAI 官方兼容 SDK (`AsyncOpenAI`) + DeepSeek API | 零黑盒封装，学透原生流式与 Tool Calling 原理；DeepSeek 性价比高且接口标准兼容 |
| **数据库** | SQLite（阶段 2 引入） | 单文件零安装，入门成本最低，后续可平滑迁移至 PostgreSQL |
| **前端框架** | React + Vite + Tailwind CSS | 全球最主流前端组合，AI 辅助生成 UI 质量最高；与后端物理分离，避免 Next.js 服务端/客户端混写导致的新手排错成本 |
| **安全与工程** | `.env` 环境变量 + Git 版本控制 + 后期 Docker 部署 | 密钥严格收口在后端本地环境，绝不暴露给前端与 Git 仓库 |

## 备选方案及放弃原因

- **方案 B（Next.js + TypeScript + Vercel AI SDK + Supabase）**：适合纯 Web 产品快速出海，但服务端/客户端混合模型对 JS/TS 新手心智负担大，SDK 封装过深不利于吃透底层原理。
- **方案 C（Python + Streamlit / Chainlit）**：原型极快，但跳过真实前端与前后端通信协议，无法达成“掌握全栈”的学习目标。
