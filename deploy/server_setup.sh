#!/usr/bin/env bash
set -euo pipefail

PUBLIC_IP="${1:-}"
if [ -z "$PUBLIC_IP" ]; then
  echo "用法: bash deploy/server_setup.sh <服务器公网IP>"
  exit 1
fi

SITE_ADDRESS="${PUBLIC_IP}.sslip.io"
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

echo "=== [1/4] 检查并配置 2 GB Swap ==="
if ! swapon --show | grep -q '/swapfile'; then
  if [ ! -f /swapfile ]; then
    sudo fallocate -l 2G /swapfile
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile
  fi
  sudo swapon /swapfile
  if ! grep -q '/swapfile' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
  fi
  echo "Swap 已开启。"
else
  echo "Swap 已存在，跳过。"
fi

echo "=== [2/4] 检查并安装 Docker ==="
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
fi
sudo systemctl enable --now docker

echo "=== [3/4] 校验密钥文件权限 ==="
if [ ! -f backend/.env ]; then
  echo "错误：未找到 backend/.env，请先配置环境变量！"
  exit 1
fi
chmod 600 backend/.env
mkdir -p data caddy_data caddy_config

echo "=== [4/4] 拉取 GitHub Actions 预构建镜像并启动 Caddy 自动 HTTPS ==="
sudo env SITE_ADDRESS="$SITE_ADDRESS" docker compose -f deploy/docker-compose.prod.yml pull
sudo env SITE_ADDRESS="$SITE_ADDRESS" docker compose -f deploy/docker-compose.prod.yml up -d
# 重启 Caddy 刷新新 app 容器的内网连接，避免更新镜像后出现 502 Bad Gateway
sudo docker restart ai-assistant-caddy >/dev/null 2>&1 || true
sudo docker image prune -f >/dev/null 2>&1 || true

echo ""
echo "======================================================"
echo "部署完成！公网 HTTPS 网址：https://${SITE_ADDRESS}"
echo "查看实时日志：sudo docker compose -f deploy/docker-compose.prod.yml logs -f"
echo "======================================================"
