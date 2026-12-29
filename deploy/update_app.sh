#!/usr/bin/env bash
# 适用于已安装 Docker Compose 的主机。显式区分仓库镜像与已在本机验证的镜像。
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"
: "${SITE_ADDRESS:?请设置 SITE_ADDRESS，例如使用指向服务器的域名}"

if [[ ! -f backend/.env ]]; then
  echo "请先准备 backend/.env，并保留原 JWT 密钥。" >&2
  exit 1
fi

if (( $# > 1 )); then
  echo "用法: bash deploy/update_app.sh [--local]" >&2
  exit 2
fi
case "${1:-}" in
  --local)
    : "${APP_IMAGE:?使用本地镜像时必须明确指定 APP_IMAGE}"
    local_image=true
    ;;
  "") local_image=false ;;
  *) echo "用法: bash deploy/update_app.sh [--local]" >&2; exit 2 ;;
esac
client=(docker)
if [[ "${DEPLOY_WITH_SUDO:-0}" == 1 ]]; then
  client=(sudo env SITE_ADDRESS="$SITE_ADDRESS" APP_IMAGE="${APP_IMAGE:-}" docker)
fi
compose=("${client[@]}" compose -f deploy/docker-compose.prod.yml)
"${compose[@]}" config --quiet
if [[ "$local_image" == true ]]; then
  "${client[@]}" image inspect "$APP_IMAGE" >/dev/null
  "${client[@]}" image inspect caddy:2-alpine >/dev/null
else
  "${compose[@]}" pull
fi

# 拉取和配置检查不会替换正在使用的容器。升级之前创建已验证的 WAL 快照。
if [[ -e data && ( ! -d data || ! -r data || ! -x data ) ]]; then
  echo "无法读取数据目录，已取消更新。" >&2
  exit 1
fi
if [[ -f data/chat.db ]]; then
  bash deploy/backup_db.sh
else
  for part in data/chat.db{,-wal,-shm,-journal}; do
    if [[ -e "$part" || -L "$part" ]]; then
      echo "数据库文件不完整，请先核对数据目录，已取消更新。" >&2
      exit 1
    fi
  done
fi
"${compose[@]}" up -d --pull never --wait --wait-timeout 120
# 应用健康后刷新 Caddy 的容器内连接。失败不报告上线成功。
"${compose[@]}" restart caddy
echo "应用已就绪，已重启 Caddy。请核对 https://${SITE_ADDRESS}/api/health 和证书状态。"
