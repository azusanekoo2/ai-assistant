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
            Core["对话路由 main.py + chat_stream.py<br/>SSE 流式 · 多工具循环 · Token 累加记账"]
            RAG["Hybrid RAG 引擎 rag.py<br/>文本/PDF/DOCX 解析 · 滑动窗口切块 · 向量+关键词 RRF"]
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
    users ||--o{ document_groups : "保存选择"
    users ||--o{ document_bookmarks : "本人收藏"
    documents ||--o{ document_bookmarks : "同账号的资料"
    doc_chunks ||--o| document_bookmarks : "原文位置"
    document_groups ||--o{ document_group_members : "有序成员"
    documents ||--o{ document_group_members : "同账号的引用"
    sessions ||--o{ messages : "包含(级联删除)"
    users ||--o{ document_uploads : "按账户认领上传任务"
    documents o|--o| document_uploads : "完成后关联"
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
        INTEGER pinned
        INTEGER revision
        TEXT created_at
        TEXT updated_at
    }
    messages {
        INTEGER id PK
        TEXT session_id FK
        TEXT role
        TEXT content
        TEXT sources_json
        TEXT trace_json
        TEXT scope_json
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
        TEXT embedding_space
        INTEGER index_revision
        INTEGER bookmark_revision
        TEXT index_mode
        TEXT created_at
    }
    document_bookmarks {
        TEXT user_id PK,FK
        TEXT id PK
        TEXT doc_id FK
        INTEGER chunk_id FK
        TEXT note
        INTEGER revision
        TEXT created_at
        TEXT updated_at
    }
    document_groups {
        TEXT user_id PK,FK
        TEXT id PK
        TEXT name
        TEXT name_key
        INTEGER revision
        TEXT updated_at
    }
    document_group_members {
        TEXT user_id PK,FK
        TEXT group_id PK,FK
        TEXT doc_id PK,FK
        INTEGER position
    }
    document_uploads {
        TEXT user_id PK,FK
        TEXT fingerprint PK
        TEXT doc_id FK,UK
        TEXT upgrade_id FK
        TEXT owner
        REAL expires_at
        TEXT upload_id
        TEXT source_key
        TEXT file_key
        TEXT pending_filename
        INTEGER total_chunks
        INTEGER processed_chunks
        REAL started_at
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
| **并发与持久化** | SQLite `WAL` 模式 + `busy_timeout = 5000` + Docker Volume | 缓解读写竞争，使用持久卷保留数据 |
| **流式体验** | FastAPI `X-Accel-Buffering: no` + Caddy `flush_interval -1` | 禁用反向代理缓冲，保证公网 HTTPS 下打字机实时吐字 |


## 4. 上传任务的并发控制

`rag.ingest_document` 在线程池中解析文件和切片。语义模式将向量端点、模型名、可选版本和有序切片编码成 JSON 并计算 SHA-256。关键词模式使用独立的指纹。登录用户 ID 与该指纹组成 `document_uploads` 的联合主键。索引只对同一个 SQLite 数据库的连接生效。

1. 首次请求通过一条条件写入认领任务，提交事务后再调用向量服务。其他内容可同时向量化。
2. 同一用户的重复请求先读索引，若任务仍在运行则异步退避等待。命中已完成任务时，同时核对文档归属和索引归属。
3. 运行中的任务每 40 秒续约一次，租约为 120 秒。失败或取消时按任务所有者释放。进程异常退出后，重复请求可在过期后接管。
4. 文档、切片、可选的 [PDF 页码记录](pdf-pages.md) 和完成状态在同一事务提交。旧任务失去所有权后无法覆盖新结果。删除文档时索引由外键级联清理。

崩溃发生在外部服务已计费、数据库尚未提交之间时，重试仍可能重复计费。此机制只协调上传，网页 MCP 审批仍使用进程内事件，部署继续采用单 Worker。

离线测试可运行 `python -m unittest tests.test_upload_index -v`。

### 4.1 字节预检和查询回执

`document_api.py` 只从登录依赖取得身份。`upload_index.py` 用随机的 `upload_id` 关联进度。它与用于写入的 `owner`、有序片段指纹和字节预检键彼此分离。查询、续约、发布和释放都绑定账号。普通文件由服务端计算字节摘要，预检输入只读，无法借此写入索引。解析规则版本、文件种类、字节数、用户和索引配置都参与预检。不同编码或行尾未命中字节预检时，仍可在服务器按最终片段复用。

`POST /api/documents` 保留同步响应。客户端可使用 `Prefer: respond-async`，服务器完成解析与认领后返回 202，在响应后执行 FastAPI 后台任务。相同内容的请求在约 15 秒内等待，仍未完成则返回含随机编号的 409。浏览器用 GET 订阅进度，受时间、次数和连续失败限制。页面刷新只恢复已认领且仍有效的任务，未发送的文件留在当前工作区内存中。

后台任务驻留于当前进程，只有认领状态、进度和完成结果进入 SQLite。进程被杀死时没有持久化的任务执行器可接续剩余批次。状态查询不会续租。客户端停止等待不等于向量服务取消或退费。

### 4.2 批次、暂存和原位升级

`vector_data.py` 验证响应中的向量有限、非零且维数一致。对带序号的批次，`rag.py` 按原序号重排并拒绝错漏。无序号时沿用服务返回顺序。多批次任务把校验后的 float32 向量顺序写入每请求独立的缓冲区，超过 2 MiB 后使用随请求关闭的临时文件。只有全部批次成功才打开最终写事务。取消时先等当前写文件或提交操作结束，再关闭缓冲区，避免工作线程读到已关闭的流。

`keyword` 模式的切片列使用空 BLOB，不伪造向量。独立上传路径避免客户端连接到不支持新参数的旧服务器时误调用向量服务。升级由 `semantic_index.py` 处理，计划标识用于检测配置变化，权限由登录和 SQL 归属检查决定。目标指纹和原资料 ID 都受并发约束。关键词资料的启用计划不能覆盖既有语义索引。只有来源失配或无法确认、且配置了向量服务的混合资料才返回独立的重建计划。用户须显式确认替换。

重建计划同时绑定目标配置、原模型、片段数、批次大小和 `index_revision`。在认领和发布两个短写事务里分别核对原索引模式和版本，生成向量期间不持有写锁。发布时逐项核对原文与编号，更新向量、文档、索引版本和去重记录。失败时回滚整笔写入，原索引和引用不变。重命名不改变索引版本。

新导入的 `file_key` 是包含账号、解析器版本、文件类型、大小和内容摘要的关键词预检键。重建后结合新服务配置派生新的语义预检键。对此字段为空的原有混合资料，服务端在下次实际接收文件、解析和核对切片指纹后才补齐。不会把原配置的预检键直接用于新配置。

## 5. 检索、来源与资料范围

- `document_store.py` 管理本人文档与片段。`document_listing.py` 和 `library_api.py` 用账号、时间和编号索引分页，补查所选文件并支持组合筛选。范围核对失败时禁止自动扩大选择。详见[资料目录](catalog.md)。`retrieval.py` 在同一只读快照内，先筛选本人且在指定范围中的文档，然后按索引顺序迭代片段。只读兼容的向量 BLOB。保存精简得分，完成两路全局排序后再取命中的原文和文件名。
- 索引来源以服务端点、模型名及 `EMBEDDING_REVISION` 的摘要标识。版本为空时沿用原始去重指纹。对已有去重记录但缺来源的资料，只有使用本人有序片段重算且原指纹一致才补录。更老的来源不明记录继续参与关键词检索。维数相同也不足以证明模型兼容。
- 关键词按英文、数字和中文连续二元组计算覆盖率。支持原有单汉字和长查询规则。向量不可用时仅按关键词排序并标注 `match_mode=keyword`。检索仍需线性扫描所选片段，并为两路完整排名保留随规模增长的得分。
- `POST /api/chat` 在创建模型客户端或写入消息之前校验所选资料全部可用。`agent.py` 只接受服务端传入的范围，模型提供的额外参数不能扩大范围。工具清单和实际调用入口都限制联网和 MCP。资料范围只限制应用提供的上下文及可调用工具，模型输出仍需核对。
- 引用快照与资料内容的生命周期独立。重命名和原位升级保留 ID，删除后历史快照仍可读。删除文档不会撤回已提交到外部服务的数据。

### 导入前检查

`import_review.py` 复用实际上传解析器、切片规则和索引指纹，在同一读事务内查询当前账号的两种索引。服务器不为检查保留文件或创建任务。只有待新建的索引会附上确认标识。确认请求必须重新提交原文件。后端重算标识，核对账号、文件名、字节、切片、解析版本和向量配置，匹配后进入原子认领流程。确认标识用于核对用户看到的计划，访问权限仍由登录凭证和 SQL 的账号条件决定。

### 指定片段与概览

`document_focus.py` 在同一账号的 SQLite 快照中按用户指定的文档和片段编号读取正文。概览至多读取 12 个片段，单段模式只读一个。任何文档或编号缺失，均在创建模型客户端和写会话之前拒绝。实际片段由服务器读取，前端不能提交替代正文。系统消息只包含固定指引，文件名与正文放在用户消息的 JSON 数据中。限定对话的历史匹配同时检查文档集合及阅读方式，单段问答还要匹配编号。

跨文档选段模式用 `document_focus.mode=passages`，预览与聊天都独立校验 1 至 12 个片段的精确位置，同一原文位置只能选一次。每份资料按编号顺序读取，查询只取本人文档与原文，不读取收藏备注。多段历史消息中的每份资料只保存本资料的编号。再次提问时仅传递相同文件次序和每份资料的相同编号组合下的近期问答，防止不同轮次的选段序号错位。

指定原文时跳过向量化和工具循环，不向模型注册任何工具。向网页和历史消息保留本次提供的所有原文，并标注抽样范围。普通检索仍按相关度展示最多六个来源。

`document_comparison.py` 在一个只读快照中对齐同账号两份文档的有序片段，只读取当页所需的正文返回浏览器。算法、重复内容的工作量限制和接口见[对比两份资料](comparison.md)。

## 6. 会话与流式传输

`api_privacy.py` 直接处理 ASGI 响应头，不读取或缓存 SSE 正文。API 返回 `Cache-Control: no-store` 与 `X-Content-Type-Options: nosniff`。参数错误不回显输入值或未知字段名，认证错误使用独立的通用消息。网页把用户搜索词放在 POST 正文，旧版 GET 查询接口继续可用。代理或第三方监控若记录了正文仍有泄露风险。

`session_api.py` 提供按账号读取、重命名、置顶与删除。旧库追加默认非置顶的 `pinned` 与初始为 1 的 `revision`。消息追加、标题或置顶更新均在各自的事务内推进版本。网页修改和确认删除前重新读取消息数与版本。写事务在取得 SQLite 写锁后再次检查账号、会话和版本，过期返回 409。更新标题或置顶不会把旧对话变为最近一次聊天。

`session_listing.py` 给侧栏按账号、置顶状态、活动时间和 ID 建索引。网页按后三列降序读取 40 条，多读一条判断是否还有下一页。续页比较完整排序键，不依赖游标所属行仍然存在。普通首页在同一读取事务中取最近活跃记录，保留登录落点。搜索仍通过 POST 正文提交，旧版不分页接口保留活动时间顺序。跨页不持有长事务，其他页面调序后客户端按会话 ID 与版本合并。详见[对话与导出](conversations.md)。

`session_export.py` 只导出本人一段对话。按当前账号和版本读取同一 SQLite 快照的标题、消息数量与有序正文。默认不查询引用、资料范围字段。先逐条生成 UTF-8 文件，超过 2 MiB 后暂存到临时磁盘。读事务结束后按块发送，发送失败、断连时也关闭文件。导出范围、接口与测量见[对话与导出](conversations.md)。

`session_store.py` 在同一快照内按会话和账号获取历史。浏览器先取最近 30 条，再用最早消息 ID 向前取。对话模型输入按本次提问的 ID 截止，最多取最近 20 条记录再筛选。限定范围的提问保存在 `scope_json` 中。新回复在 Trace 记下原提问 ID，防止同一会话多个标签页乱序完成时误归到另一组资料。旧回复沿用与前一个提问的邻接关系。

`completion_round.py` 合并 SDK 流片段。正文需要 `finish_reason=stop`，请求工具需要 `tool_calls` 和完整的参数对象。整批工具必须属于本轮提供的清单且编号连续、调用 ID 唯一，最终纯文本轮不再接受工具。没有结束标志、长度截断、过滤或无效调用时，保留部分可见正文和服务已报告的用量，并将状态标为失败。每轮只采用最后一份累计用量，在多轮之间相加。配置 OpenAI 兼容服务时需要核对这些结束标志。

`chat_transport.py` 在 15 秒无输出时发送 SSE 注释保活。发送失败、取消和正常结束都会关闭本次模型客户端和生成器。工具失败信息只做必要分类，避免将 SDK 的原始错误发给对话模型。部分回复保存在当前用户的会话，使用 `trace.finish_status` 标记中断或失败，后续不会当作完整回复使用。

MCP 审批从创建请求时起按单调时钟计时，默认 60 秒。用户可在页面查看完整待执行参数。审批绑定请求所属账号，过期、拒绝或断连都不会授权未执行的工具。已开始执行的工具不保证可撤销。

前端每个登录周期创建独立工作区，HTTP 请求绑定该周期的取消信号。跨标签页换号和退出时清空队列、草稿，取消历史加载及流式请求。切换会话期间禁用发送。草稿与选择只保留在当前用户的内存中，不写入浏览器持久存储。登录令牌仍沿用项目原有的本地存储方式。

模型输出的 Markdown 图片默认只展示替代文字与目标主机。用户单独点击后，浏览器才会请求相应图片，禁用来源页传递。点击仍会让图片服务收到网络地址、请求网址及浏览器依自身策略携带的站点信息。相对路径、非 HTTP(S) 协议及带用户信息的网址不会生成可加载的图片或链接。该行为独立于服务器网页工具的逐跳公网检查。

完整操作和返回码见 [资料库说明](library.md)。可重复的基准与验证步骤见 [验证说明](verification.md)。

## 原文收藏

`bookmark_store.py` 以联合外键约束账号与资料、资料与片段，使用原文行 ID 关联。同一账号的一份资料中，一个片段只能有一条收藏。读取片段时仅返回当前页的收藏与备注存在标记，不返回备注原文。收藏搜索使用请求正文，限定范围中的任一文档不可访问时返回 404。原文详情和收藏写入不会把备注加入检索与提示词。

在同一写事务里核对收藏版本，修改后推进资料的 `bookmark_revision`。删除文档前用 `references` 核对收藏数量、备注数量和该版本，有收藏时必须确认对应版本，防止另一个标签页刚刚写下的内容被删除。收藏版本和语义索引版本相互独立。详情与兼容边界见[收藏与备注](bookmarks.md)。

## 资料组与片段预览

`document_groups.py` 只保存有序文档引用，组名经 NFC 和大小写归一后在本账号内唯一。成员通过 `(user_id,group_id)`、`(user_id,doc_id)` 联合外键绑定同一账号。写入以短事务核对完整选择和期望版本，删除文档时在同一事务推进受影响组的版本并级联清理成员。空组保留，不能直接用于查询。对话和查找使用用户确认过的文档 ID 快照，后续组编辑不会改写历史问答。

`POST /api/documents/retrieve` 复用 `rag.search_passages`。未启用语义时不检查兼容向量、不发送模型请求、不读取向量 BLOB。启用后需先通过完整的选定范围校验，查询向量不可用则保留本地关键词结果。对话继续使用原 `hybrid_search` 返回结构。纯关键词下仅在相邻 RRF 排名的得分之差严格大于四位小数舍入精度时才用有界候选集。保留原同分顺序，收集到足够多完全覆盖查询词的片段后可以停止读取。语义与关键词融合时仍使用全局排名。
