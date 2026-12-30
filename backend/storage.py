"""SQLite 连接、路径与事务边界。"""

from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from typing import Iterator

# 默认本地数据库文件路径：backend/chat.db（容器部署时可通过 DB_PATH 环境变量指向数据卷）
DEFAULT_DB_PATH = Path(__file__).resolve().parent / "chat.db"


def get_db_path(db_path: Path | None = None) -> Path:
    """解析实际使用的 SQLite 路径：显式传参 > DB_PATH 环境变量 > 默认本地路径。"""
    if db_path is not None:
        return Path(db_path)
    env_path = os.getenv("DB_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    target_path = get_db_path(db_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(target_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def scope_clause(document_ids):
    """仅供使用 d 别名的查询追加参数化范围。空选择绝不隐式扩大为全库。"""
    if document_ids is None:
        return ""
    if not document_ids:
        return " AND 0"
    return " AND d.id IN (" + ",".join("?" for _ in document_ids) + ")"
