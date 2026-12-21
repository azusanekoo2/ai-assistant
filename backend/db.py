"""SQLite 数据库封装层（阶段 4：多用户隔离 + 会话/消息 Token 统计 + 知识库文档与向量切片）。

共 5 张核心表：
- users：注册用户账号与 bcrypt 加盐密码哈希
- sessions：历史会话目录（按 user_id 严格隔离）
- messages：每条对话记录（含 RAG 引用来源 sources_json 与 prompt/completion Token 统计）
- documents：用户上传的文档元信息（按 user_id 严格隔离）
- doc_chunks：文档切块后的文本与 Embedding 二进制向量（外键级联删除）
"""

from contextlib import contextmanager
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import numpy as np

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


def _now_iso() -> str:
    """返回当前 UTC 时间的 ISO 字符串（方便按字符串直接排序）。"""
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """创建数据库连接上下文：自动建目录、提交/回滚事务，并在退出时关闭连接防止锁泄漏。"""
    target_path = get_db_path(db_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(target_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    # 必须显式开启外键检查，ON DELETE CASCADE 级联删除才会生效
    conn.execute("PRAGMA foreign_keys = ON")
    # 多用户并发写入时最多等待 5 秒再报锁冲突
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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

            CREATE INDEX IF NOT EXISTS idx_doc_chunks_doc_id
                ON doc_chunks(doc_id);
            """
        )

        # 平滑迁移：为阶段 2/3 老库补齐新列，确保历史数据零丢失
        session_cols = _table_columns(conn, "sessions")
        if "user_id" not in session_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN user_id TEXT")

        doc_cols = _table_columns(conn, "documents")
        if "user_id" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN user_id TEXT")

        msg_cols = _table_columns(conn, "messages")
        if "sources_json" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN sources_json TEXT")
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
            "CREATE INDEX IF NOT EXISTS idx_documents_user_id ON documents(user_id)"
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


def get_session(
    session_id: str,
    user_id: str | None = None,
    db_path: Path | None = None,
) -> dict | None:
    """查询单条会话；传入 user_id 时强制校验归属权，防止越权访问他人会话。"""
    with get_conn(db_path) as conn:
        if user_id is not None:
            row = conn.execute(
                """
                SELECT id, user_id, title, created_at, updated_at
                FROM sessions
                WHERE id = ? AND user_id = ?
                """,
                (session_id, user_id),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT id, user_id, title, created_at, updated_at
                FROM sessions
                WHERE id = ?
                """,
                (session_id,),
            ).fetchone()
    return dict(row) if row else None


def delete_session(
    session_id: str,
    user_id: str,
    db_path: Path | None = None,
) -> bool:
    """删除指定用户的会话（外键级联自动清空其下所有消息）。"""
    with get_conn(db_path) as conn:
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
    db_path: Path | None = None,
) -> dict:
    """写入一条消息并更新会话活跃时间（首条用户消息自动生成会话标题）。"""
    now = _now_iso()
    sources_json = json.dumps(sources, ensure_ascii=False) if sources else None
    safe_prompt = max(0, int(prompt_tokens or 0))
    safe_completion = max(0, int(completion_tokens or 0))

    with get_conn(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO messages (
                session_id, role, content, sources_json,
                prompt_tokens, completion_tokens, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                role,
                content,
                sources_json,
                safe_prompt,
                safe_completion,
                now,
            ),
        )
        message_id = cursor.lastrowid

        if role == "user":
            count_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE session_id = ? AND role = 'user'",
                (session_id,),
            ).fetchone()
            if count_row["cnt"] == 1:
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
        "sources": sources or [],
        "prompt_tokens": safe_prompt,
        "completion_tokens": safe_completion,
        "created_at": now,
    }


def _row_to_message(row: sqlite3.Row) -> dict:
    """将数据库消息行格式化为前端友好的字典（解析 sources_json 与 Token 统计）。"""
    sources = []
    if row["sources_json"]:
        try:
            sources = json.loads(row["sources_json"])
        except json.JSONDecodeError:
            sources = []
    return {
        "id": row["id"],
        "session_id": row["session_id"],
        "role": row["role"],
        "content": row["content"],
        "sources": sources,
        "prompt_tokens": int(row["prompt_tokens"] or 0),
        "completion_tokens": int(row["completion_tokens"] or 0),
        "created_at": row["created_at"],
    }


def get_messages(
    session_id: str,
    limit: int | None = None,
    db_path: Path | None = None,
) -> list[dict]:
    """查询指定会话的历史消息（按时间正序）。"""
    with get_conn(db_path) as conn:
        if limit is None:
            rows = conn.execute(
                """
                SELECT id, session_id, role, content, sources_json,
                       prompt_tokens, completion_tokens, created_at
                FROM messages
                WHERE session_id = ?
                ORDER BY id ASC
                """,
                (session_id,),
            ).fetchall()
            return [_row_to_message(row) for row in rows]

        rows = conn.execute(
            """
            SELECT id, session_id, role, content, sources_json,
                   prompt_tokens, completion_tokens, created_at
            FROM messages
            WHERE session_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (session_id, limit),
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


# ==================== 知识库文档与向量切片 CRUD（按 user_id 严格隔离） ====================


def create_document_with_chunks(
    user_id: str,
    filename: str,
    file_size: int,
    embedding_model: str,
    chunks: list[str],
    embeddings: list[list[float]],
    db_path: Path | None = None,
) -> dict:
    """在同一事务中原子写入指定用户的文档元信息与全部切片向量（失败自动回滚）。"""
    if not chunks or len(chunks) != len(embeddings):
        raise ValueError("切片数量与向量数量不匹配或为空")

    doc_id = uuid.uuid4().hex[:12]
    now = _now_iso()

    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents (
                id, user_id, filename, file_size, chunk_count, embedding_model, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (doc_id, user_id, filename, file_size, len(chunks), embedding_model, now),
        )

        # 将每个向量转成紧凑的 float32 二进制字节（BLOB），省空间且读取极快
        chunk_rows = [
            (
                doc_id,
                idx + 1,
                text,
                np.asarray(vec, dtype=np.float32).tobytes(),
            )
            for idx, (text, vec) in enumerate(zip(chunks, embeddings))
        ]
        conn.executemany(
            """
            INSERT INTO doc_chunks (doc_id, chunk_index, content, embedding)
            VALUES (?, ?, ?, ?)
            """,
            chunk_rows,
        )

    return {
        "id": doc_id,
        "user_id": user_id,
        "filename": filename,
        "file_size": file_size,
        "chunk_count": len(chunks),
        "embedding_model": embedding_model,
        "created_at": now,
    }


def list_documents(
    user_id: str,
    db_path: Path | None = None,
) -> list[dict]:
    """查询指定用户在知识库中已上传的全部文档（按上传时间倒序）。"""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, user_id, filename, file_size, chunk_count, embedding_model, created_at
            FROM documents
            WHERE user_id = ?
            ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def delete_document(
    doc_id: str,
    user_id: str,
    db_path: Path | None = None,
) -> bool:
    """删除指定用户的文档（外键级联自动清空 doc_chunks 中对应的切片与向量）。"""
    with get_conn(db_path) as conn:
        cursor = conn.execute(
            "DELETE FROM documents WHERE id = ? AND user_id = ?",
            (doc_id, user_id),
        )
        return cursor.rowcount > 0


def get_all_chunks(
    user_id: str,
    db_path: Path | None = None,
) -> list[dict]:
    """仅加载指定用户的文档切片及其二进制向量，从底层杜绝跨用户 RAG 检索泄漏。"""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                c.id,
                c.doc_id,
                c.chunk_index,
                c.content,
                c.embedding,
                d.filename,
                d.embedding_model
            FROM doc_chunks AS c
            JOIN documents AS d ON c.doc_id = d.id
            WHERE d.user_id = ?
            ORDER BY c.doc_id, c.chunk_index ASC
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]
