"""SQLite 表结构迁移、用户和会话存储。"""

from pathlib import Path
import sqlite3
import uuid

# 保留已有 db.* 接口，文档和检索使用同一连接实现。
from document_store import (
    create_document_with_chunks, delete_document, get_all_chunks, list_documents,
)
from session_store import (
    add_message, create_session, delete_session, get_messages, get_session, get_user_usage,
    list_sessions, message_page, search_sessions,
)
from storage import DEFAULT_DB_PATH, get_conn, get_db_path, now_iso as _now_iso
import bookmark_store
import document_groups
import upload_index
import pdf_origin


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
                pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1)),
                revision INTEGER NOT NULL DEFAULT 1,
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
                index_revision INTEGER NOT NULL DEFAULT 1,
                bookmark_revision INTEGER NOT NULL DEFAULT 0,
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

        # 平滑迁移：为阶段 2/3 老库补齐新列，确保历史数据零丢失
        session_cols = _table_columns(conn, "sessions")
        if "user_id" not in session_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN user_id TEXT")

        if "pinned" not in session_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1))")
        if "revision" not in session_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")

        doc_cols = _table_columns(conn, "documents")
        if "user_id" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN user_id TEXT")

        if "embedding_space" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN embedding_space TEXT")

        if "index_revision" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN index_revision INTEGER NOT NULL DEFAULT 1")

        if "bookmark_revision" not in doc_cols:
            conn.execute("ALTER TABLE documents ADD COLUMN bookmark_revision INTEGER NOT NULL DEFAULT 0")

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
            "CREATE INDEX IF NOT EXISTS idx_session_recent ON sessions(user_id, updated_at DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_session_sidebar ON sessions(user_id, pinned DESC, updated_at DESC, id DESC)"
        )
        # 资料组同时建立文档所有者的联合唯一索引，兼容旧库、无需重建原表。
        document_groups.initialize(conn)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_recent ON documents(user_id, created_at DESC, id DESC)"
        )
        upload_index.initialize(conn)
        bookmark_store.initialize(conn)
        pdf_origin.initialize(conn)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chunks_doc_position ON doc_chunks(doc_id, chunk_index)"
        )


# ==================== 用户认证 CRUD（阶段 4 新增） ====================


class RegistrationClosed(Exception):
    """一次性注册已由其他请求完成。"""


def _has_users(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def has_users(db_path: Path | None = None) -> bool:
    with get_conn(db_path) as conn:
        return _has_users(conn)


def create_user(
    username: str,
    password_hash: str,
    db_path: Path | None = None,
    *,
    first_only: bool = False,
) -> dict:
    """创建新用户。若为全库首位注册用户，自动认领阶段 2/3 遗留的无主历史会话与文档。"""
    normalized_username = username.strip().lower()
    user_id = uuid.uuid4().hex[:12]
    now = _now_iso()

    with get_conn(db_path) as conn:
        # 先拿写锁再判断，避免两个进程同时通过首位注册检查。密码哈希已在事务外完成。
        conn.execute("BEGIN IMMEDIATE")
        first = not _has_users(conn)
        if first_only and not first:
            raise RegistrationClosed
        conn.execute(
            """
            INSERT INTO users (id, username, password_hash, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, normalized_username, password_hash, now),
        )

        # 首位注册用户（通常是项目主人）自动接管本地老库中尚未绑定 user_id 的数据
        if first:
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
