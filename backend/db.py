"""SQLite 表结构迁移、用户和会话存储。"""

import json
from pathlib import Path
import sqlite3
import uuid

# 保留已有 db.* 接口，文档和检索使用同一连接实现。
from document_store import (
    create_document_with_chunks, delete_document, get_all_chunks, list_documents,
)
from storage import DEFAULT_DB_PATH, get_conn, get_db_path, now_iso as _now_iso
import upload_index


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    """查询指定表当前的全部列名，用于幂等平滑迁移老库。"""
    return {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    }


def init_db(db_path: Path | None = None) -> None:
    """初始化并平滑升级表结构（兼容阶段 2 / 阶段 3 已有的 chat.db 数据）。"""
    with get_conn(db_path) as conn:
        # 开启 WAL（预写日志）模式：允许多个用户并发读的同时安全写入
        conn.execute("PRAGMA journal_mode = WAL")

        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                sources_json TEXT,
                trace_json TEXT,
                scope_json TEXT,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_messages_session_id
                ON messages(session_id);

            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                filename TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                chunk_count INTEGER NOT NULL,
                embedding_model TEXT NOT NULL,
                embedding_space TEXT,
                index_mode TEXT NOT NULL DEFAULT 'hybrid' CHECK(index_mode IN ('keyword', 'hybrid')),
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS doc_chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_id TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                content TEXT NOT NULL,
                embedding BLOB NOT NULL,
                FOREIGN KEY (doc_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            """
        )

        conn.execute("BEGIN IMMEDIATE")
        upload_index.initialize(conn)

        # 平滑迁移：为阶段 2/3 老库补齐新列，确保历史数据零丢失
        session_cols = _table_columns(conn, "sessions")
        if "user_id" not in session_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN user_id TEXT")

        doc_cols = _table_columns(conn, "documents")
        if "user_id" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN user_id TEXT")

        if "embedding_space" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN embedding_space TEXT")

        if "index_mode" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN index_mode TEXT NOT NULL DEFAULT 'hybrid'")

        msg_cols = _table_columns(conn, "messages")
        if "sources_json" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN sources_json TEXT")
        if "trace_json" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN trace_json TEXT")
        if "scope_json" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN scope_json TEXT")
        if "prompt_tokens" not in msg_cols:
            conn.execute(
                "ALTER TABLE messages ADD COLUMN prompt_tokens INTEGER NOT NULL DEFAULT 0"
            )
        if "completion_tokens" not in msg_cols:
            conn.execute(
                "ALTER TABLE messages ADD COLUMN completion_tokens INTEGER NOT NULL DEFAULT 0"
            )

        # 确保 user_id 索引在迁移补列之后总是存在
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_owner_id ON documents(user_id, id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chunks_doc_position ON doc_chunks(doc_id, chunk_index)"
        )


# ==================== 用户认证 CRUD（阶段 4 新增） ====================


def create_user(
    username: str,
    password_hash: str,
    db_path: Path | None = None,
) -> dict:
    """创建新用户。若为全库首位注册用户，自动认领阶段 2/3 遗留的无主历史会话与文档。"""
    normalized_username = username.strip().lower()
    user_id = uuid.uuid4().hex[:12]
    now = _now_iso()

    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO users (id, username, password_hash, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, normalized_username, password_hash, now),
        )

        # 首位注册用户（通常是项目主人）自动接管本地老库中尚未绑定 user_id 的数据
        total_users = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
        if total_users == 1:
            conn.execute(
                "UPDATE sessions SET user_id = ? WHERE user_id IS NULL",
                (user_id,),
            )
            conn.execute(
                "UPDATE documents SET user_id = ? WHERE user_id IS NULL",
                (user_id,),
            )

    return {
        "id": user_id,
        "username": normalized_username,
        "created_at": now,
    }


def get_user_by_username(
    username: str,
    db_path: Path | None = None,
) -> dict | None:
    """按用户名查询完整用户记录（含 password_hash，仅供登录密码校验使用）。"""
    normalized_username = username.strip().lower()
    with get_conn(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, username, password_hash, created_at
            FROM users
            WHERE username = ?
            """,
            (normalized_username,),
        ).fetchone()
    return dict(row) if row else None


def get_user_by_id(
    user_id: str,
    db_path: Path | None = None,
) -> dict | None:
    """按用户 ID 查询公开资料（绝不返回 password_hash）。"""
    with get_conn(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, username, created_at
            FROM users
            WHERE id = ?
            """,
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


# ==================== 会话与消息 CRUD（按 user_id 严格隔离） ====================


def create_session(
    user_id: str,
    title: str = "新对话",
    db_path: Path | None = None,
) -> dict:
    """为指定用户新建一条会话记录并返回。"""
    session_id = uuid.uuid4().hex[:12]
    now = _now_iso()
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO sessions (id, user_id, title, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (session_id, user_id, title, now, now),
        )
    return {
        "id": session_id,
        "user_id": user_id,
        "title": title,
        "created_at": now,
        "updated_at": now,
    }


def list_sessions(
    user_id: str,
    db_path: Path | None = None,
) -> list[dict]:
    """查询指定用户的全部历史会话，按最近活跃时间倒序排列。"""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, user_id, title, created_at, updated_at
            FROM sessions
            WHERE user_id = ?
            ORDER BY updated_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def search_sessions(
    user_id: str,
    keyword: str,
    db_path: Path | None = None,
) -> list[dict]:
    """按关键词搜索指定用户的历史会话（同时匹配会话标题与消息正文，严格隔离 user_id）。"""
    cleaned = keyword.strip()
    if not cleaned:
        return list_sessions(user_id=user_id, db_path=db_path)

    # 转义 LIKE 通配符，防止用户输入 % 或 _ 触发全表匹配
    escaped = cleaned.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"

    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT s.id, s.user_id, s.title, s.created_at, s.updated_at
            FROM sessions AS s
            LEFT JOIN messages AS m ON m.session_id = s.id
            WHERE s.user_id = ?
              AND (s.title LIKE ? ESCAPE '\\' OR m.content LIKE ? ESCAPE '\\')
            ORDER BY s.updated_at DESC
            """,
            (user_id, pattern, pattern),
        ).fetchall()
    return [dict(row) for row in rows]


def get_session(session_id: str, user_id: str, db_path: Path | None = None) -> dict | None:
    """读取指定用户的单条会话。"""
    with get_conn(db_path) as conn:
        row = conn.execute(
            """SELECT id, user_id, title, created_at, updated_at
               FROM sessions WHERE id = ? AND user_id = ?""",
            (session_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def delete_session(
    session_id: str,
    user_id: str,
    db_path: Path | None = None,
) -> bool:
    """删除指定用户的会话（外键级联自动清空其下所有消息）。"""
    with get_conn(db_path) as conn:
        conn.execute(
            "DELETE FROM messages WHERE session_id IN (SELECT id FROM sessions WHERE id = ? AND user_id = ?)",
            (session_id, user_id),
        )
        cursor = conn.execute(
            "DELETE FROM sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        )
        return cursor.rowcount > 0


def add_message(
    session_id: str,
    role: str,
    content: str,
    sources: list[dict] | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    trace: dict | None = None,
    db_path: Path | None = None,
    *,
    user_id: str,
    document_scope: list[dict] | None = None,
) -> dict | None:
    """写入一条消息并更新会话活跃时间（首条用户消息自动生成会话标题）。"""
    now = _now_iso()
    sources_json = json.dumps(sources, ensure_ascii=False) if sources else None
    trace_json = json.dumps(trace, ensure_ascii=False) if trace else None
    safe_prompt = max(0, int(prompt_tokens or 0))
    safe_completion = max(0, int(completion_tokens or 0))

    scope_json = json.dumps(document_scope, ensure_ascii=False) if document_scope else None
    with get_conn(db_path) as conn:
        cursor = conn.execute(
            """INSERT INTO messages (
                   session_id, role, content, sources_json, trace_json, scope_json,
                   prompt_tokens, completion_tokens, created_at
               )
               SELECT id, ?, ?, ?, ?, ?, ?, ?, ? FROM sessions WHERE id = ? AND user_id = ?""",
            (role, content, sources_json, trace_json, scope_json, safe_prompt, safe_completion,
             now, session_id, user_id),
        )
        # 会话可能在模型流式回复期间被删除，不向孤立或不属于本人的会话写入。
        if not cursor.rowcount:
            return None
        message_id = cursor.lastrowid
        title = None
        if role == "user":
            earlier = conn.execute(
                """SELECT 1 FROM messages m JOIN sessions s ON s.id = m.session_id
                   WHERE s.user_id = ? AND s.id = ? AND m.role = 'user' AND m.id < ? LIMIT 1""",
                (user_id, session_id, message_id),
            ).fetchone()
            if not earlier:
                clean = " ".join(content.strip().split())
                title = (clean[:20] + ("..." if len(clean) > 20 else "")) or "新对话"
        conn.execute(
            "UPDATE sessions SET title = COALESCE(?, title), updated_at = ? WHERE id = ? AND user_id = ?",
            (title, now, session_id, user_id),
        )

    return {
        "id": message_id,
        "session_id": session_id,
        "role": role,
        "content": content,
        "sources": sources or [],
        "document_scope": document_scope or [],
        "trace": trace,
        "prompt_tokens": safe_prompt,
        "completion_tokens": safe_completion,
        "created_at": now,
    }


def _row_to_message(row: sqlite3.Row) -> dict:
    """将数据库消息行格式化为前端友好的字典（解析 sources_json、trace_json 与 Token 统计）。"""
    sources = []
    if row["sources_json"]:
        try:
            sources = json.loads(row["sources_json"])
        except json.JSONDecodeError:
            sources = []
    trace = None
    if "trace_json" in row.keys() and row["trace_json"]:
        try:
            trace = json.loads(row["trace_json"])
        except json.JSONDecodeError:
            trace = None
    try:
        document_scope = json.loads(row["scope_json"] or "[]")
    except json.JSONDecodeError:
        document_scope = []
    return {
        "id": row["id"],
        "session_id": row["session_id"],
        "role": row["role"],
        "content": row["content"],
        "sources": sources,
        "document_scope": document_scope,
        "trace": trace,
        "prompt_tokens": int(row["prompt_tokens"] or 0),
        "completion_tokens": int(row["completion_tokens"] or 0),
        "created_at": row["created_at"],
    }


def get_messages(
    session_id: str,
    limit: int | None = None,
    db_path: Path | None = None,
    *,
    user_id: str,
) -> list[dict]:
    """只读取本人会话，按时间正序返回最近 limit 条。"""
    sql = """SELECT m.* FROM messages m JOIN sessions s ON s.id = m.session_id
             WHERE s.user_id = ? AND s.id = ?"""
    with get_conn(db_path) as conn:
        if limit is None:
            rows = conn.execute(sql + " ORDER BY m.id ASC", (user_id, session_id))
            return [_row_to_message(row) for row in rows]
        rows = conn.execute(
            sql + " ORDER BY m.id DESC LIMIT ?", (user_id, session_id, limit),
        ).fetchall()
        return [_row_to_message(row) for row in reversed(rows)]


def get_user_usage(
    user_id: str,
    db_path: Path | None = None,
) -> dict:
    """汇总指定用户的累计 Token 消耗（仅统计仍保留的会话记录）。"""
    with get_conn(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COALESCE(SUM(m.prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(m.completion_tokens), 0) AS completion_tokens
            FROM messages AS m
            JOIN sessions AS s ON m.session_id = s.id
            WHERE s.user_id = ?
            """,
            (user_id,),
        ).fetchone()
    prompt_tokens = int(row["prompt_tokens"] or 0)
    completion_tokens = int(row["completion_tokens"] or 0)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }
