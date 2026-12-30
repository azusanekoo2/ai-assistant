# Google Cloud 公网 HTTPS 部署与升级

生产编排使用预构建镜像。**本地分支尚未发布时，默认远端镜像可能缺少文档去重等新功能。** `deploy/docker-compose.prod.yml` 没有 `build` 项，在生产 Compose 命令中追加 `--build` 也不会把本地代码编入镜像。仓库根目录的 `docker-compose.yml` 才用于本地构建和开发。

## 主机与网络

- 在 Google Cloud 控制台确认实际结算账号、区域、外部 IP、磁盘、网络和计算费用，按需设置预算告警。免费额度和会员权益需在自己的结算页面核实。模型费用另外计算。
- 可从 Ubuntu LTS 和有持久磁盘的 E2 实例起步。小内存主机建议在另一台同架构机器构建镜像。给 SQLite、快照、向量暂存和新旧镜像都留出空间。大文件会增加内存与磁盘占用。
- 使用受控域名指向服务器，放通 80、443 给 Caddy 签发证书和提供 HTTPS。限制 SSH 来源，不向公网暴露应用端口 8000、数据库或 Docker 接口。临时测试可考虑 `公网IPv4.sslip.io`，需确认 DNS 解析、第三方服务可用性及证书签发限制。
- 在服务器上安装 Python 3、Bash、Docker Engine 和支持 `up --wait` 的 Docker Compose v2。先检查 `docker compose version`、`df -h`、`free -h` 和 `swapon --show`。小内存实例可按主机规范添加交换空间。

## 配置和升级前准备

将对应版本的源码传到主机，进入仓库根目录。新装时从样例创建配置，**已有部署沿用原配置和 JWT 签名密钥**，下列命令不会覆盖已存在的文件。

```bash
umask 077
test -e backend/.env || cp backend/.env.example backend/.env
chmod 600 backend/.env
mkdir -p data
```

在受信任终端编辑 `backend/.env`。新装可用 `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` 生成独立的 `JWT_SECRET_KEY`。按需配置对话和向量服务。不要将配置、备份或数据卷提交到仓库或上传到镜像。Compose 强制使用主机的 `./data/chat.db`，原生开发库 `backend/chat.db` 不会自动迁入。

升级前记录原镜像的精确版本和配置，在业务停止写入后保留一份独立的[已校验快照并演练恢复](backup.md)。确认数据卷路径正确。老的无账号资料会归第一个注册者，请在受控网络确认资料归属，完成首个账号初始化后再对外开放。保持单 Worker，网页审批依赖进程内事件。

## 注册与首个账号

生产启动前先确定注册方式。修改 `backend/.env` 后重新应用生产编排，让应用容器载入新配置。镜像需包含对应版本的后端与网页。

| REGISTRATION_MODE | 注册行为 |
|---|---|
| `single` | 适合个人实例。数据库中还没有账号时，凭邀请码注册第一个账号，此后只允许登录。不会停用已存在的其他账号 |
| `invite` | 持有同一邀请码的人均可注册，各账号的文档、索引和会话仍独立。可以轮换邀请码，已有账号登录不受影响 |
| `closed` | 仅可使用已有账号登录。空库使用该项时没有可登录的账号 |
| `open` 或未设置 | 保持原版公开注册。无论是否填入邀请码都不检查，登录用户均可能用到服务器的模型额度 |

`single` 和 `invite` 还要设置 `REGISTRATION_INVITE_CODE`。单独运行一次 `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`，仅通过安全通道交给需要注册的人。未知模式、邀请码缺失、长度不在 16 至 128 位内、使用占位符或与 JWT 密钥相同都会关闭受限注册。使用前核对 HTTPS。不要把邀请码写进网址或日志。

如果需要将没有账号的旧库开放给多人，先用 `single` 初始化并确认资料，之后再切换为 `invite`。首个账号创建及旧记录绑定在同一个数据库事务里完成。不会重新分配已绑定的文档或会话。若所有用户早已注册，可以直接选 `closed`。

## 启动方式

以下两种启动方式任选其一。将示例域名换成自己的地址，`SITE_ADDRESS` 不含协议或路径。需要提权运行 Docker 时，在调用脚本前使用 `export DEPLOY_WITH_SUDO=1`。本地检查和数据库备份仍由当前主机用户执行，该用户需能读取数据库及 WAL。

## 使用尚未发布的本地版本

在可信、同架构且资源足够的构建机上，从目标提交的干净工作副本构建并运行[容器回归](verification.md)。源码 ZIP 没有 Git 元数据时，请把 `TAG` 替换为交接文件中对应的提交短号。

```bash
TAG=$(git rev-parse --short=12 HEAD)
docker build -t "ai-assistant:$TAG" .
bash scripts/smoke_container.sh "ai-assistant:$TAG"
docker save -o "ai-assistant-$TAG.tar" "ai-assistant:$TAG"
sha256sum "ai-assistant-$TAG.tar"
```

若构建机与服务器不同，通过受信任的通道传送镜像包并核对校验值，在目标机执行 `docker load -i "ai-assistant-$TAG.tar"`。在目标机设好相同的 `TAG`，提前准备好 `caddy:2-alpine`。有网络时可用 `docker pull caddy:2-alpine`。以下命令仅使用已有镜像。

```bash
export SITE_ADDRESS=assistant.example.com
export APP_IMAGE="ai-assistant:${TAG:?请设置已验证的版本号}"
bash deploy/update_app.sh --local
```

## 使用已发布的远端版本

确认对应镜像确已发布，优先指定不可变的摘要或可追溯的提交标签。未指定 `APP_IMAGE` 会使用 `ghcr.io/azusanekoo2/ai-assistant:latest`。先核对该标签对应的版本。

```bash
export SITE_ADDRESS=assistant.example.com
export APP_IMAGE=ghcr.io/azusanekoo2/ai-assistant:已发布的版本号
bash deploy/update_app.sh
```

首次安装也可检查并使用 `bash deploy/server_setup.sh <公网IPv4>`。该脚本会修改主机交换空间和 fstab，按需从 Docker 官方地址安装 Docker，启动系统服务并使用 sslip.io 域名，最后调用远端镜像更新流程。已有 Docker 或使用本地镜像时直接调用更新脚本即可。

## 核对与回退

更新脚本先校验配置、确认两份镜像。发现已有数据库时，先执行 `deploy/backup_db.sh`。更新后等待 Compose 就绪，随后重启 Caddy。脚本遇错退出，不会清理其他项目的镜像。外部 DNS、证书、旧镜像是否提供健康检查以及更新后业务是否正常都需要额外核对。

```bash
docker compose -f deploy/docker-compose.prod.yml ps
docker compose -f deploy/docker-compose.prod.yml logs --tail=80 app caddy
curl -fsS "https://$SITE_ADDRESS/api/health"
```

再核对账号登录、旧会话、原始资料、重名或改名重传、引用和资料隔离。出现异常时先暂停写入，保留故障现场和原数据目录，参考[恢复说明](backup.md)切换到匹配的旧镜像与已验证的数据库副本。脚本不会自动回滚数据库。停止服务可在保留上述环境变量的同一终端执行 `docker compose -f deploy/docker-compose.prod.yml down`。
