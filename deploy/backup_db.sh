#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SRC_DB="${PROJECT_DIR}/data/chat.db"
BACKUP_DIR="${PROJECT_DIR}/backups"
KEEP_DAYS=7

if [ ! -f "$SRC_DB" ]; then
  echo "[跳过] 未找到数据库文件：$SRC_DB"
  exit 0
fi

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y%m%d-%H%M%S)"
DST_DB="${BACKUP_DIR}/chat-${STAMP}.db"

# 使用 SQLite 官方在线热备 API（安全兼容 WAL 模式，无需停机）
python3 - "$SRC_DB" "$DST_DB" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1], timeout=10.0)
dst = sqlite3.connect(sys.argv[2])
try:
    with dst:
        src.backup(dst)
finally:
    dst.close()
    src.close()
PY

chmod 600 "$DST_DB"
# 仅保留最近 7 份备份，防止占满磁盘
ls -1t "${BACKUP_DIR}"/chat-*.db 2>/dev/null | tail -n +$((KEEP_DAYS + 1)) | xargs -r rm -f
echo "[OK] SQLite 在线热备完成：$DST_DB"
