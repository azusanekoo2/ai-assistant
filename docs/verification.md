# 验证、性能与已知限制

所有示例在主项目根目录运行。需要 Python 3.13、Node 22，离线测试使用临时 SQLite 文件、合成资料和模拟模型。首次安装依赖、浏览器、构建镜像可能需要联网。无需真实模型密钥或生产数据库。

## 本地回归

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
python -m unittest discover -s tests -v
(cd frontend && npm ci && npm test && npm run build)

# 此项在 Git 工作副本中运行
python scripts/check_file_size.py --all

python -m pip install playwright
python -m playwright install --with-deps chromium
python tests/browser/run.py --full-wait --screenshots ../browser-checks
```

若已有系统 Chromium，脚本优先使用。省略 `--full-wait` 会缩短重复上传等待时间，适合开发期间快速复跑。截图仅含临时测试数据。停止、故障恢复测试会主动模拟超时，进程退出状态和断言决定是否通过。

| 覆盖 | 核对点 |
|---|---|
| 去重与所有权 | 多请求、独立四进程、另一个用户、租约过期或被接管、失败回滚、删除重传、鉴权与任务号 |
| 资料库 | 文件预检、PDF 报错、仅关键词导入、升级费用确认、原位更新、取消、并发重命名、旧向量来源、分页与引用 |
| Web | 双标签真实等待 15 秒，300 KiB 同内容提交三次仅一次文件 POST，刷新进度恢复，退出换号，移动端，选定范围与草稿 |
| 长会话与 SSE | 71 条历史分三页，加载失败及延迟响应，停止、重试、审批、超时、引用与问题关联 |
| 召回 | 示例手册与现有评测集 16 道有证据的问题，纯关键词检索的前四条结果均含预期证据。没有评判生成答案 |

## 升级演练

含完整交接 Git 历史时运行 `python scripts/verify_legacy_upgrade.py`。脚本从主分支基线 `0dc84f6` 与原始去重提交 `a4028ec` 读取当时的后端模块，在独立进程中为每版生成只含两个模拟账号的临时库。用[在线快照工具](backup.md)备份并恢复到独立目录，在恢复副本上两次执行迁移后核对所有原有列，包括旧文件名、会话、用量、切片、向量字节、引用和已有租约。测试无来源索引的关键词回退、有来源的去重复用和任务状态隔离，校验 SQLite 结构与外键。不会读取工作目录的数据库或用户配置。

在受测数据上，两版均通过。原始去重版改名重传保留原 ID，迁移后的检查与重传均未引发模型请求。更老、未绑定账号的阶段 3 测试库另由 `test_api_and_security.py` 覆盖。真实数据库升级仍需备份与隔离演练。

## 验证容器和持久化

```bash
docker build -t ai-assistant:local-verification \
  --build-arg NPM_REGISTRY=https://registry.npmjs.org \
  --build-arg PIP_INDEX_URL=https://pypi.org/simple .
bash scripts/smoke_container.sh
```

脚本只使用本机指定镜像。创建断网容器、独立匿名卷和两个临时账号，检查静态入口、MCP 启动、JWT、跨账号访问拒绝、独立去重、关键词入库、两批语义升级与限定范围的流式对话。真实 SDK 连接容器内的模拟服务。接着重启同一容器并重新登录，检查引用、问题关联、文档和去重，断言没有新模型请求。退出时停止并自动清理该容器和卷。不要在业务容器内直接运行 `tests/container/smoke.py`。

本轮在云端构建时仅在安装依赖的指令里通过 BuildKit secret 挂载环境所需的代理 CA。验证了运行层没有该挂载或用户配置。仓库 Dockerfile 仍适用于常规网络。GitHub Actions 对拉取请求执行本地验证。发布流程在登录镜像仓库前验证镜像，只有通过后才会发布同一镜像。当前改动仅在本地验证，未触发远端发布。

## 部署脚本验证

`python -m unittest tests.test_sqlite_snapshot tests.test_update_app -v` 以临时数据库和命令替身覆盖在线快照、独立恢复、轮换、本地与远端镜像选择、配置校验、残留 WAL、备份失败停止、启动等待和 Caddy 重启顺序。另用测试配置解析了本地及生产 Compose 的镜像与挂载路径。这些检查不涉及真实主机更新、证书签发或生产数据。操作步骤见[部署手册](deploy-gcp.md)。

## 可复现基准

```bash
export OPENBLAS_NUM_THREADS=1
python scripts/benchmark_retrieval.py --sizes 32 1000 5000 10000 --dimensions 3072 --repeats 11
python scripts/benchmark_upload.py --sizes 32 1000 5000 10000 --dimensions 3072 --repeats 5
python scripts/benchmark_history.py --messages 1000 --limit 30 --repeats 10
```

有完整 Git 历史时，可用 `git worktree add --detach ../rag-base a4028ec` 与 `git worktree add --detach ../upload-base 08e8310` 导出对应的旧版。在上面前两条 Python 命令末尾分别追加 `--backend-dir ../rag-base/backend`、`--backend-dir ../upload-base/backend`。使用当前工作副本的脚本运行各版本，避免不同测试方法混入对比。

以下为一次同环境回归的观测值，Python 3.13.5、SQLite 3.46.1、NumPy 2.6.0，优化后版本为 `3427ff4`。耗时取中位数。峰值在单独一轮用 Python `tracemalloc` 测量，仅反映受跟踪分配，不能等同于整个进程的常驻内存。数据不含外部服务耗时或费用，受缓存、硬件与并发负载影响。

### 混合检索

固定随机种子、3072 维向量、合成中文语料、相同查询，预热后重复 11 次。相对原去重版 `a4028ec`，四种规模返回的前四个片段编号与顺序均一致。

| 片段数 | 原耗时 ms | 新耗时 ms | 原峰值 MiB | 新峰值 MiB |
|---:|---:|---:|---:|---:|
| 32 | 2.81 | 2.82 | 0.50 | 0.05 |
| 1,000 | 83.37 | 19.94 | 13.73 | 0.23 |
| 5,000 | 437.98 | 90.97 | 68.33 | 1.10 |
| 10,000 | 1,246.48 | 295.18 | 136.48 | 2.19 |

### 文档入库

对比暂存优化前的 `08e8310`。每次使用新库，模拟服务复用向量模板，每轮都检查切片数、写入字节数、改名重传和批次数。10,000 片时共 313 批，向量 BLOB 合计 122,880,000 字节。大文件峰值明显下降，耗时随规模有升有降。

| 片段数 | 原耗时 ms | 新耗时 ms | 原峰值 MiB | 新峰值 MiB |
|---:|---:|---:|---:|---:|
| 32 | 18.59 | 16.90 | 0.43 | 0.45 |
| 1,000 | 391.69 | 428.93 | 12.46 | 2.63 |
| 5,000 | 2,069.12 | 1,779.58 | 61.98 | 4.72 |
| 10,000 | 4,196.20 | 4,271.46 | 123.81 | 9.25 |

### 历史消息

同一条含 1,000 条消息的临时会话，每条模拟回答有三条引用。读库并编码 JSON 的 10 次中位数从完整读取的 34.89 ms 变为首批 30 条的 1.63 ms，未压缩正文从 3,325,614 字节变为 99,985 字节。这里只统计首次打开会话的服务器端工作，向前翻页仍需后续请求。

## 边界

- 没有运行依赖真实模型的 30 题回答评测、线上压力测试或生产部署。历史模型成绩见 [原评测报告](eval-report.md)。
- 大规模检索仍需扫描候选片段。向量暂存超过阈值后使用临时磁盘，需保证空间可用。
- 服务商已接收请求而本地尚未提交时进程异常退出，重试可能再次计费。过期租约能阻止旧任务覆盖新结果，无法撤销外部请求。
- 上传锁协调使用同一 SQLite 文件。网页 MCP 审批仍依赖进程内事件，保持单 Worker。上线前应另行备份并在隔离副本演练数据库升级。
