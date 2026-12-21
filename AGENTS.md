# AGENTS.md

个人 AI 知识助手（FastAPI + React 19 + SQLite WAL + Agentic Hybrid RAG + 联网工具 + Docker/Caddy）。

## 必读路标
- 界面与配色规范（含用户已纠正项）：`DESIGN.md`
- 架构与安全设计：`docs/architecture.md`
- 阶段决策记录：`docs/decisions-tech-stack.md`、`docs/decisions-stage4.md`
- AI Evals 评测报告：`docs/eval-report.md`
- 云端部署与备份手册：`docs/deploy-gcp.md`

## 开发与验证命令
- 后端单元测试（零网络依赖，必过）：
  `backend/venv/Scripts/python -m unittest discover -s tests -v`
- 前端生产构建校验：
  `cd frontend && npm run build`
- 30 题真实 AI Evals（需配置真实 `.env` 密钥）：
  `backend/venv/Scripts/python evals/run_eval.py`
- 提交前文件大小检查（已挂 `.git/hooks/pre-commit`）：
  `python scripts/check_file_size.py`

## 项目特有红线与踩坑记录
1. **严禁泄露机密**：`backend/.env`、`*.db*`、`data/`、`evals/results_latest.json` 严禁进入 Git 或 Docker 镜像层。
2. **多用户严格隔离（IDOR）**：所有会话、文档、搜索与 RAG 切片查询必须在 SQL 层强制带 `WHERE user_id = ?`。
3. **SSRF 拦截**：`backend/web_tools.py` 抓取网页必须经过 `validate_public_url` 校验全量 DNS 解析 IP 为公网地址，且重定向逐跳重验。
4. **单容器构建清单**：新增 `backend/*.py` 模块时，必须同步更新 `Dockerfile` 的 `COPY` 行，否则线上容器启动会 `ModuleNotFoundError`。
5. **线上升级防 502**：更新 `ai-assistant-app` 镜像后必须重启 `ai-assistant-caddy`（已收口在 `deploy/server_setup.sh`）。

## 代码整洁纪律
- 提交被文件大小钩子（> 20 KB）拒了，照报错按职责拆文件再提交，不要绕过钩子。
- 写新函数、新规则前，先搜项目里有没有现成的，同一条业务规则只保留一处。
