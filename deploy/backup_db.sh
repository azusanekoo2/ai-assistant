#!/usr/bin/env bash
# 保留既有运维入口。复制、验证、发布成功后才轮换本工具生成的历史快照。
set -euo pipefail
umask 077
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$SCRIPT_DIR/sqlite_snapshot.py" backup
