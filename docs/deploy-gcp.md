# Google Cloud (GCP) 公网 HTTPS 部署手册

本手册带你使用 **Google One AI Pro 会员每月赠送的 10 美元 Google Cloud 信用额度**（叠加 GCP 永久免费层），把「个人 AI 知识助手」零成本部署到公网，并用 **Caddy + `sslip.io`** 自动拿到浏览器正规 HTTPS 绿锁（无需单独买域名）。

---

## 第 1 步：领取 Google One AI Pro 的每月 10 美元额度

1. 用订阅了 **Google AI Pro** 的**个人主账号**登录 [Google Developer Program](https://developers.google.com/program)（或 [Google AI Studio](https://aistudio.google.com) 账单页），确认激活会员权益并领取每月的 **10 美元 Google Cloud 信用额度**。
2. 前往 [Google Cloud 控制台](https://console.cloud.google.com/) → **结算（Billing）**，确保你的项目关联了已领取额度的结算账号。
3. **强烈建议设预算告警**：在 **结算 → 预算和提醒** 中新建一条 `5 美元` 预算提醒，心里彻底有底。

---

## 第 2 步：创建 `e2-micro` 云虚拟机

进入 **Compute Engine → 虚拟机实例 → 创建实例**：

| 配置项 | 推荐值 | 说明 |
| :--- | :--- | :--- |
| **名称** | `ai-assistant` | 任意英文小写名称 |
| **区域（Region）** | **台湾 `asia-east1`** 或 **新加坡 `asia-southeast1`**（延迟最低，10 美元额度包圆）<br>或 **美西 `us-west1`**（命中 Always Free 永久免费层） | 均支持直连 DeepSeek + Google Gemini Embedding API |
| **机型** | **E2 系列 → `e2-micro`**（2 共享核，1 GB 内存） | 运行本容器仅占 ~150 MB 内存 |
| **启动磁盘** | **Ubuntu 24.04 LTS**，标准永久性磁盘 **30 GB** | 30 GB 在免费磁盘额度内，SQLite 持久化盘 |
| **防火墙** | ✅ 勾选 **允许 HTTP 流量** 与 **允许 HTTPS 流量** | 开放 80 / 443 端口供 Caddy 签发证书与用户访问 |

点击 **创建**，等待约 30 秒，记下分配给它的 **外部 IP**（例如 `34.80.12.34`）。

---

## 第 3 步：SSH 登录服务器并初始化环境

在 GCP 控制台点击实例右侧的 **SSH** 按钮直接打开网页终端，依次执行：

### 3.1 开启 2 GB Swap（防止 1 GB 内存构建前端时内存不足）
```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

### 3.2 安装 Docker 与 Docker Compose 插件
```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
newgrp docker
docker --version && docker compose version
```

---

## 第 4 步：拉取代码并配置服务器 `.env`

```bash
git clone <你的GitHub仓库地址> ~/ai-assistant
cd ~/ai-assistant
cp backend/.env.example backend/.env
```

生成一条 32 字节随机 `JWT_SECRET_KEY`，然后编辑 `backend/.env`：
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
nano backend/.env
```

在 `backend/.env` 中填入：
- `DEEPSEEK_API_KEY`：你的真实 DeepSeek Key
- `EMBEDDING_API_KEY`：你的真实 Gemini Key
- `JWT_SECRET_KEY`：刚才生成的随机字符串
- `JWT_EXPIRE_HOURS=168`

按 `Ctrl + O` 回车保存，`Ctrl + X` 退出。

---

## 第 5 步：一键启动并自动签发公网 HTTPS 证书

假设你的服务器外部 IP 是 `34.80.12.34`，直接使用免费的 `sslip.io` 泛解析域名 `34.80.12.34.sslip.io`（它会自动把该域名指向你的 IP，Caddy 会全自动向 Let's Encrypt 申请正规 HTTPS 证书）：

```bash
cd ~/ai-assistant
SITE_ADDRESS=34.80.12.34.sslip.io docker compose -f deploy/docker-compose.prod.yml up -d --build
```

查看启动日志（看到 Caddy 证书签发成功与 Uvicorn `Application startup complete` 即大功告成）：
```bash
docker compose -f deploy/docker-compose.prod.yml logs -f
```

现在打开手机或电脑浏览器，访问：
> **`https://34.80.12.34.sslip.io`**

注册第一个账号即可开始使用，发给朋友注册新账号，双方会话与知识库完全独立隔离！

---

## 日常运维速查

- **拉取新代码并无损更新**（`./data/chat.db` 不会丢失）：
  ```bash
  cd ~/ai-assistant
  git pull
  SITE_ADDRESS=34.80.12.34.sslip.io docker compose -f deploy/docker-compose.prod.yml up -d --build
  ```
- **安全热备数据库（推荐 · 支持定时自动备份，保留最近 7 份）**：
  ```bash
  bash ~/ai-assistant/deploy/backup_db.sh
  # 加入每天凌晨 03:30 自动热备（WAL 模式安全备份，不锁库）：
  (crontab -l 2>/dev/null; echo "30 3 * * * bash $HOME/ai-assistant/deploy/backup_db.sh") | crontab -
  ```
- **停止服务**：
  ```bash
  docker compose -f deploy/docker-compose.prod.yml down
  ```
