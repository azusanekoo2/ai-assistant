# 个人 AI 知识助手与多工具 Agent 工作台

用浏览器管理自己的 TXT、Markdown、PDF 和 [Word 文档](docs/word.md)，按原文查找、核对引用，或选定资料向模型提问。系统使用 React 19、FastAPI 和 SQLite WAL，支持多账号、流式回答、网页检索与需要用户确认的 MCP 工具。

**初次体验不需要模型密钥。** 启动后注册账号，打开「资料库」，选择「关键词导入」，导入 [示例手册](docs/sample-rag-handbook.md)。输入 `ERR-E407`，打开命中的片段，即可查看上下文或复制原文。模型配置与数据流见 [资料库使用说明](docs/library.md)。

## 使用场景

| 你想做的事 | 在哪里操作 | 外部模型调用 |
|---|---|---|
| 整理、重命名或搜索资料 | 侧栏「文档资料」或输入框旁的书本图标 | 不需要 |
| 只有零散关键词，想先看证据 | 「找相关片段」，回车按相关度查找，点击结果核对原文，可限于所选资料 | 默认不调用模型。「加入语义检索」可能向向量服务发送查询词，不生成回答 |
| [按原 PDF 页码核对引用](docs/pdf-pages.md) | 打开新导入的 PDF，点总页数跳转。跨页片段显示全部来源页，复制引用保留页号 | 不需要 |
| [分页浏览和筛选资料](docs/catalog.md) | 按文件类型、索引、收藏状态和搜索范围筛选，支持跨页选择与核对 | 不需要 |
| [收藏原文并写私人备注](docs/bookmarks.md) | 点片段旁的书签图标保存。资料库上方的「我的收藏」支持按备注、文件名和原文搜索，可按结果下载 TXT 或 JSON | 不需要，备注不自动加入问答 |
| 重复使用同一组文件 | 勾选后通过右上角「资料组」保存，下次选用即可一起查找或提问 | 保存、更新、删除组均不调用模型 |
| 找出已存在的相同正文 | 资料库的「查找重复」，跨索引核对本人资料，逐份查看，不自动合并或删除 | 不需要 |
| [粘贴笔记到资料库](docs/import-review.md#粘贴文字) | 输入名称和正文，可先下载 TXT 或 Markdown 副本。「检查文字」后核对片段再导入 | 输入和下载不上传。检查会发到应用服务器。默认仅关键词 |
| [批量导入前检查](docs/import-review.md) | 资料库的「导入前检查」可预览文字、跳过重复内容、选择保留的文件名和估算向量批次 | 需要上传到应用服务器检查，勾选并确认后才会调用向量服务 |
| [管理上传队列](docs/import-review.md#暂停后续提交和核对复用结果) | 暂停后续提交、取消未发出的任务、筛出需处理项或打开已复用的原文件 | 已受理的请求仍可能计费，查询进度不再发送文件 |
| 保存可按关键词检索的资料 | 「资料库」中选择「新文件仅按关键词导入」。未配置向量服务时自动采用此模式 | 导入期间不调用模型 |
| 启用语义检索 | 配置向量服务后普通上传，或打开关键词资料并确认「启用语义检索」 | 向向量服务提交原文片段，可能收费 |
| [查看两份资料的变化](docs/comparison.md) | 勾选两份后点「对比资料」，核对增删、变化与原文 | 不需要 |
| 更换模型后继续使用原资料 | 备份后在阅读器核对「重建语义索引」，原编号与引用保留 | 确认替换后向当前向量服务提交原文片段，可能收费 |
| [问全部个人资料](docs/library-chat.md) | 不勾选文件时点「仅查全部资料」，跨页查询，范围包含筛选外的文件 | 关闭网页和 MCP。对话模型可见问题、同模式历史和检索结果，检索词可能发给向量服务 |
| 只问所选文件 | 勾选最多 10 份资料，再点「用所选资料提问」 | 对话模型接收问题和检索结果，兼容的语义索引可触发查询向量化。本轮停用联网和 MCP |
| [跨文档选段提问](docs/selected-passages.md) | 从收藏、阅读器或检索结果选至多 12 段，点「核对选段」，带回输入框后再发送 | 核对不调用模型，发送时调用对话模型，不附私人备注 |
| 问某一段，或概览整组资料 | 在阅读器点「问这段」，或选好资料后在输入框上方点「资料概览」。发送前可看范围 | 直接把指定原文或最多 12 段概览样本交给对话模型，不请求向量或工具 |
| 核对答案 | 展开引用，点击「查看上下文」或「复制引用」 | 阅读片段不调用模型 |
| 整理对话 | 在侧栏点「管理对话」，改标题、置顶或核对消息数量后删除 | 不需要 |
| [下载一段完整对话](docs/conversations.md) | 「管理对话」中展开「导出对话」，选择 TXT 或 JSON，可单独勾选附上引用 | 不需要 |
| 查看旧会话 | 按标题、正文或资料的「相关会话」定位原消息，向前或向后翻页 | 不需要 |

未限定资料时保留原有的混合检索、网页搜索与阅读、MCP 审批、快速与深度模式、工具轨迹和用量统计。联网地址会经过公网 IP 校验，重定向逐跳复验。停止生成或网络中断时，已经收到的部分回复会保留并标注状态。可将原问题和资料范围放回输入框，检查后手动发送。

## 重复上传与并发处理

- 每个账号独立去重。同一索引模式下，改名不影响已处理内容的复用。内容变化会产生新文档，删除后可以重新上传。关键词与语义两种模式可以各保留一份。
- 浏览器支持多选和拖入文件，同时处理两个任务。安全上下文下，对至少 256 KiB 的文件优先核对字节摘要。命中已有资料时无需再传正文。服务器独立解析并计算新文件的切片指纹。
- 大文件支持 HTTP 202 异步回执。相同切片的并发请求最多等待约 15 秒，随后可收到含任务号的 HTTP 409。网页按 `Retry-After` 查询任务状态，刷新后可恢复等待。网络中断或超时时不会自动重传文件。
- 语义索引按服务地址、模型名、可选的 `EMBEDDING_REVISION` 以及有序切片识别。同名模型在原端点替换时应主动更新版本。旧向量的来源无法确认、模型变更或服务不可用时，仍支持关键词检索。不会自动合并旧文档或重建收费索引。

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

完整架构图、数据库 ER 关系与安全设计见 [docs/architecture.md](docs/architecture.md)。

## 技术栈

- **后端**：Python 3.13 · FastAPI · Uvicorn · `AsyncOpenAI` · `bcrypt` · `PyJWT` · `pypdf` · `NumPy` · `ddgs` · `httpx` · `BeautifulSoup4`
- **前端**：React 19 · Vite · Tailwind CSS v4 · `react-markdown` · `remark-gfm` · `rehype-highlight` · `lucide-react`
- **数据库与部署**：SQLite（WAL 模式）· Docker 多阶段构建 · Docker Compose · Caddy 2

## 演进历程

- [x] **阶段 1**：极简流式 AI 聊天室（FastAPI 异步 SSE + React 前端）
- [x] **阶段 2**：SQLite 会话持久化、左侧历史会话栏与多轮对话记忆
- [x] **阶段 3**：Agentic Hybrid RAG 个人文档知识库与原文引用卡片
- [x] **阶段 4**：多用户 JWT 鉴权、Token 用量统计、Docker 单容器打包与 GCP 公网 HTTPS 上线
- [x] **阶段 5**：Markdown 代码高亮一键复制、联网搜索与网页精读（防 SSRF）、暗色 UI 重设计、会话搜索与 GitHub Actions 自动构建
- [x] **阶段 6**：AI Evals 自动化评测体系（30 题黄金考卷、3 策略检索消融实验与 LLM-as-a-Judge 忠实度裁判）
- [x] **阶段 7**：异步 stdio MCP 工具接入、网页端 Human-in-the-Loop 审批流、实时折叠 Agent Trace 面板与 DeepSeek V4 快速/深度双模切换
- [x] **阶段 8**　按账号去重与任务恢复、可搜索资料库、关键词导入、限定资料问答、显式语义升级与长会话翻页

## 历史 AI Evals 指标

以下是既有版本的真实模型评测记录。当前版本的离线回归和模拟服务基准单独见 [验证与性能说明](docs/verification.md)。

基于 30 题黄金评测集（精确编号 8 + 语义改写 8 + 防幻觉陷阱 6 + 多工具路由 8）的真实运行结果（详见 [docs/eval-report.md](docs/eval-report.md)）：

| 评测维度 | 指标 | 实测结果 |
| :--- | :--- | :---: |
| **混合检索 RRF** | Hit@4 / MRR@4（对比纯向量 MRR 0.958） | **100.0%** / **0.969** |
| **端到端回答正确率** | LLM-as-a-Judge Correctness | **100.0%** (22/22) |
| **防幻觉忠实度** | LLM-as-a-Judge Faithfulness | **100.0%** (22/22，经 Prompt 迭代由 95.5% 提升) |
| **防幻觉专项陷阱** | 查无内容拒绝编造率 | **100.0%** (6/6) |
| **多工具路由准确率** | RAG / 联网搜索 / 直接回复选择 | **100.0%** (30/30) |

## 快速开始

### 1. 准备运行环境

开发和 CI 使用 Python 3.13、Node.js 22。以下命令从仓库根目录执行。

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
(cd frontend && npm ci)
```

Windows Git Bash 可用 `source .venv/Scripts/activate`。仅在还没有本地配置时，用 `cp backend/.env.example backend/.env` 创建配置。保留已有的 JWT 签名密钥、数据库路径和服务端点。请勿提交实际的配置文件。

| 配置 | 用途 |
|---|---|
| `JWT_SECRET_KEY` | 生产使用固定的高强度随机密钥，建议至少 32 个随机字节。缺省时只在当前进程有效，重启后需重新登录 |
| `REGISTRATION_MODE` | 未配置时兼容旧版开放注册。个人公网实例建议用 `single`，首次注册需要邀请码，之后自动关闭。多人可选 `invite`，只允许登录用 `closed` |
| `REGISTRATION_INVITE_CODE` | `single`、`invite` 需要独立生成的 16～128 位随机码。勿复用 JWT 密钥。仅在注册表单输入，详见[部署说明](docs/deploy-gcp.md#注册与首个账号) |
| `DEEPSEEK_API_KEY` | 仅对话需要，支持自定义 `DEEPSEEK_BASE_URL`、快速与深度模型 |
| `EMBEDDING_API_KEY` | 仅向量服务需要。使用兼容 OpenAI 的端点，同时设置 `EMBEDDING_BASE_URL` 与 `EMBEDDING_MODEL` |
| `EMBEDDING_REVISION` | 默认留空兼容原去重指纹。配置变更不会主动发起向量请求 |
| `DB_PATH` | 本地默认 `backend/chat.db`，容器内默认 `/app/data/chat.db` |

### 2. 启动网页

在已激活虚拟环境的终端运行 `python backend/main.py`，再在第二个终端运行 `cd frontend && npm run dev`。打开 `http://localhost:5173`。Vite 会把 `/api` 转发给本机 8000 端口。

### 3. 单容器运行

```bash
docker compose up -d --build
```

Compose 读取 `backend/.env`。打开 `http://127.0.0.1:8000`，数据库位于宿主机 `./data/chat.db`。升级前备份数据库，首次打开会自动迁移表结构。**保持单 Worker**，网页审批依赖进程内事件。公网部署、Caddy 和备份步骤见 [部署手册](docs/deploy-gcp.md)。

### 4. 离线验证

```bash
python -m unittest discover -s tests -v
(cd frontend && npm test && npm run build)
python scripts/check_file_size.py --all
```

最后一条用于 Git 工作副本。真实模型评测需要有效密钥且可能收费，不属于上述离线验证。浏览器、容器重启和基准测试命令见 [验证说明](docs/verification.md)。

## 项目文档

- [资料库操作、模型调用与接口约定](docs/library.md)
- [验证、性能和已知限制](docs/verification.md)
- [系统架构与安全设计](docs/architecture.md)
- [历史 AI Evals 评测报告](docs/eval-report.md)
- [界面设计规范](DESIGN.md)
- [初始技术选型决策](docs/decisions-tech-stack.md)
- [阶段 4 鉴权与容器化决策](docs/decisions-stage4.md)
- [SQLite 在线备份、恢复与升级演练](docs/backup.md)
- [Google Cloud 公网 HTTPS 部署手册](docs/deploy-gcp.md)
