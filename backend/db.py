"""SQLite 数据库封装层（阶段 2：会话持久化与多轮历史记录）。

设计原则：使用 Python 标准库自带的 sqlite3 与原生 SQL，
让你直观看到建表、外键级联删除、参数化防 SQL 注入的底层原理。
"""

from contextlib import contextmanager
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

# 默认数据库文件路径：backend/chat.db（已被 .gitignore 的 *.db 屏蔽，不会提交到 Git）
DEFAULT_DB_PATH = Path(__file__).resolve().parent / "chat.db"


def _now_iso() -> str:
    """返回当前 UTC 时间的 ISO 字符串（方便按字符串直接排序）。"""
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn(db_path: Path = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """创建数据库连接上下文：自动提交/回滚事务，并在退出时确保关闭连接防止文件锁泄漏。"""
    conn = sqlite3.connect(db_path)
    # row_factory 设为 sqlite3.Row 后，查询结果可以像字典一样用 row["title"] 取值
    conn.row_factory = sqlite3.Row
    # 关键细节：SQLite 默认关闭外键检查，必须显式开启，ON DELETE CASCADE 级联删除才会生效
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path = DEFAULT_DB_PATH) -> None:
    """初始化两张核心表：sessions（会话表）和 messages（消息表）。"""
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_messages_session_id
                ON messages(session_id);
            """
        )


def create_session(title: str = "新对话", db_path: Path = DEFAULT_DB_PATH) -> dict:
    """新建一条会话记录并返回。"""
    session_id = uuid.uuid4().hex[:12]
    now = _now_iso()
    with get_conn(db_path) as conn:
        # 安全规范：一律用 ? 占位符传参，严禁字符串拼接 SQL，彻底杜绝 SQL 注入
        conn.execute(
            "INSERT INTO sessions (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (session_id, title, now, now),
        )
    return {
        "id": session_id,
        "title": title,
        "created_at": now,
        "updated_at": now,
    }


def list_sessions(db_path: Path = DEFAULT_DB_PATH) -> list[dict]:
    """查询所有历史会话，按最近活跃时间倒序排列（最新聊过的排在最上面）。"""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT id, title, created_at, updated_at FROM sessions ORDER BY updated_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def get_session(session_id: str, db_path: Path = DEFAULT_DB_PATH) -> dict | None:
    """根据 ID 查询单条会话，不存在则返回 None。"""
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT id, title, created_at, updated_at FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return dict(row) if row else None


def delete_session(session_id: str, db_path: Path = DEFAULT_DB_PATH) -> bool:
    """删除指定会话（开启外键级联删除后，该会话下的所有 messages 会自动清空）。"""
    with get_conn(db_path) as conn:
        cursor = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        return cursor.rowcount > 0


def add_message(
    session_id: str,
    role: str,
    content: str,
    db_path: Path = DEFAULT_DB_PATH,
) -> dict:
    """往指定会话写入一条消息，并顺手更新会话活跃时间（首条提问自动生成标题）。"""
    now = _now_iso()
    with get_conn(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, now),
        )
        message_id = cursor.lastrowid

        # 用客观事实判断：查询该会话里用户消息总数是否刚好为 1（刚刚插入的这一条）
        # 绝不能靠“标题 == '新对话'”来猜，否则用户第一句真的发“新对话”时，第二句会错误覆盖标题
        if role == "user":
            count_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE session_id = ? AND role = 'user'",
                (session_id,),
            ).fetchone()
            is_first_user_msg = count_row["cnt"] == 1
            if is_first_user_msg:
                clean = " ".join(content.strip().split())
                new_title = clean[:20] + ("..." if len(clean) > 20 else "")
                conn.execute(
                    "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                    (new_title or "新对话", now, session_id),
                )
            else:
                conn.execute(
                    "UPDATE sessions SET updated_at = ? WHERE id = ?",
                    (now, session_id),
                )
        else:
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (now, session_id),
            )

    return {
        "id": message_id,
        "session_id": session_id,
        "role": role,
        "content": content,
        "created_at": now,
    }


def get_messages(
    session_id: str,
    limit: int | None = None,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[dict]:
    """查询指定会话的历史消息（按时间正序）。

    传 limit（如 20）时：先取最新的 20 条，再反转为从旧到新的正序，
    用于发给大模型做多轮上下文，既保留最新记忆又防止 Token 超限。
    """
    with get_conn(db_path) as conn:
        if limit is None:
            rows = conn.execute(
                """
                SELECT id, session_id, role, content, created_at
                FROM messages
                WHERE session_id = ?
                ORDER BY id ASC
                """,
                (session_id,),
            ).fetchall()
            return [dict(row) for row in rows]

        rows = conn.execute(
            """
            SELECT id, session_id, role, content, created_at
            FROM messages
            WHERE session_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
        # 倒序查出最新 N 条后反转，恢复成“先问后答”的自然对话顺序
        return [dict(row) for row in reversed(rows)]
