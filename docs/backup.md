# SQLite 备份、恢复与升级演练

此工具在宿主机执行，只依赖 Python 3 标准库，不发出网络请求。以下示例从仓库根目录运行。Docker Compose 把 `./data/chat.db` 映射为容器内的 `/app/data/chat.db`。本地开发若在 `backend/chat.db`，请使用下方的指定路径复制命令。

## 保留七份在线备份

```bash
bash deploy/backup_db.sh
```

原入口会调用 `deploy/sqlite_snapshot.py backup`。输出的路径形如 `backups/chat-20261230-100100-012345-a1b2c3d4.db`。无数据库时提示跳过。可以在服务运行期间执行，SQLite 的备份接口包含 WAL 内已提交的数据。大库、磁盘压力或持续写入可能影响延迟。在线复制默认限时约五分钟，完整性检查另计。

1. 输入以只读方式打开，保留 WAL 可见性。副本先写入目标目录的临时文件，Linux 文件权限为 `0600`。
2. 副本切换为独立文件，检查会话表、资料表配对、SQLite 完整性与外键。失败时不会轮换历史备份。
3. 通过同目录的硬链接原子发布，已有目标或同名 WAL、SHM、回滚日志会阻止恢复。文件系统需支持硬链接。目录清理仅处理本工具和旧脚本命名的独立普通文件，保留本次快照及最近六份。其他命名的手工归档、符号链接和带日志文件的快照会跳过。

备份含所有账号的私密资料、密码哈希与历史问答。文件权限不提供静态加密。只让受信任的运维人员访问，使用独立的加密存储保留异机副本。不要把实际备份、配置文件或数据卷放进 Git、镜像或源码交接包。

## 恢复到新位置

将下例的 `BACKUP` 换成刚才输出的文件路径。恢复只创建一份新文件，**不会替换运行中的数据库**。

```bash
BACKUP=backups/chat-20261230-100100-012345-a1b2c3d4.db
python3 deploy/sqlite_snapshot.py verify "$BACKUP"
python3 deploy/sqlite_snapshot.py restore "$BACKUP" backups/rehearsal/chat.db
```

指定输入时也可以复制本地开发库，例如 `python3 deploy/sqlite_snapshot.py restore backend/chat.db backups/dev-check.db`。每次选一个尚不存在的目标文件。工具不删除现有文件或 SQLite 日志。不要用单独复制正在写入的主库文件来替代在线快照。

## 本地检查升级

在已安装后端依赖的 Python 环境中，对**恢复副本**执行两次迁移和完整性检查。以下命令不启动服务，不载入业务密钥，不调用模型。

```bash
PYTHONPATH=backend python - <<'PY'
from pathlib import Path
import db
from deploy.sqlite_snapshot import verify
path = Path("backups/rehearsal/chat.db")
verify(path)
for _ in range(2):
    db.init_db(path)
    verify(path)
print("副本升级与校验完成")
PY
```

若需完全使用合成测试数据，在包含旧提交的 Git 工作副本运行 `python scripts/verify_legacy_upgrade.py`。它覆盖两版旧库生成、在线备份、独立恢复、重复迁移、账号隔离、引用、旧向量与去重验证。

## 实际切换前

- 明确备份时间点。恢复更早的记录会丢失该时间点之后的变更。记录当前镜像版本、容器配置和数据卷位置，保留原 JWT 密钥。
- 暂停写入，等上传任务结束，保留最新的已校验备份。用新目录单独恢复目标版本，核对账号、关键文档和会话。较旧的无主数据需要先在受控环境确认归属。
- 让应用使用完整的新数据目录，避免把旧库的 WAL 或 SHM 与新文件混放。保留原目录和匹配的旧镜像以便回滚。不要直接在运行中的卷内覆盖 `chat.db`。
- 使用单 Worker 启动，等待健康检查成功。使用生产 Caddy 时重启 Caddy，检查登录、资料库、历史会话和实际域名的健康接口。发现异常先停止写入，再用对应版本及原数据目录回退。工具不会自动进行这些上线操作。
