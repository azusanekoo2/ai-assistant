"""SQLite 数据库封装层（阶段 3：会话持久化 + 知识库文档与向量切片表）。

共 4 张核心表：
- sessions：历史会话目录
- messages：每条对话记录（含可选的 RAG 引用来源 sources_json）
- documents：用户上传的文档元信息
- doc_chunks：文档切块后的文本与 Embedding 二进制向量（外键级联删除）
"""

from contextlib import contextmanager
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import numpy as np

# 默认数据库文件路径：backend/chat.db（已被 .gitignore 的 *.db 屏蔽，不会提交到 Git）
DEFAULT_DB_PATH = Path(__file__).resolve().parent / "chat.db"


def _now_iso() -> str:
    """返回当前 UTC 时间的 ISO 字符串（方便按字符串直接排序）。"""
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn(db_path: Path = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """创建数据库连接上下文：自动提交/回滚事务，并在退出时确保关闭连接防止文件锁泄漏。"""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    # 必须显式开启外键检查，ON DELETE CASCADE 级联删除才会生效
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
    """初始化并平滑升级表结构（兼容阶段 2 已有的 chat.db 数据）。"""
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
                sources_json TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_messages_session_id
                ON messages(session_id);

            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                chunk_count INTEGER NOT NULL,
                embedding_model TEXT NOT NULL,
                created_at TEXT NOT NULL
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

        # 平滑迁移：如果使用的是阶段 2 的老 chat.db（messages 表还没 sources_json 列），自动补上
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(messages)").fetchall()
        }
        if "sources_json" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN sources_json TEXT")


# ==================== 会话与消息 CRUD ====================


def create_session(title: str = "新对话", db_path: Path = DEFAULT_DB_PATH) -> dict:
    """新建一条会话记录并返回。"""
    session_id = uuid.uuid4().hex[:12]
    now = _now_iso()
    with get_conn(db_path) as conn:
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
    """查询所有历史会话，按最近活跃时间倒序排列。"""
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
    """删除指定会话（外键级联自动清空其下所有消息）。"""
    with get_conn(db_path) as conn:
        cursor = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        return cursor.rowcount > 0


def add_message(
    session_id: str,
    role: str,
    content: str,
    sources: list[dict] | None = None,
    db_path: Path = DEFAULT_DB_PATH,
) -> dict:
    """写入一条消息并更新会话活跃时间（首条用户消息自动生成会话标题）。"""
    now = _now_iso()
    sources_json = json.dumps(sources, ensure_ascii=False) if sources else None

    with get_conn(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO messages (session_id, role, content, sources_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (session_id, role, content, sources_json, now),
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
        "created_at": now,
    }


def _row_to_message(row: sqlite3.Row) -> dict:
    """将数据库消息行格式化为前端友好的字典（解析 sources_json）。"""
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
        "created_at": row["created_at"],
    }


def get_messages(
    session_id: str,
    limit: int | None = None,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[dict]:
    """查询指定会话的历史消息（按时间正序）。"""
    with get_conn(db_path) as conn:
        if limit is None:
            rows = conn.execute(
                """
                SELECT id, session_id, role, content, sources_json, created_at
                FROM messages
                WHERE session_id = ?
                ORDER BY id ASC
                """,
                (session_id,),
            ).fetchall()
            return [_row_to_message(row) for row in rows]

        rows = conn.execute(
            """
            SELECT id, session_id, role, content, sources_json, created_at
            FROM messages
            WHERE session_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
        return [_row_to_message(row) for row in reversed(rows)]


# ==================== 知识库文档与向量切片 CRUD ====================


def create_document_with_chunks(
    filename: str,
    file_size: int,
    embedding_model: str,
    chunks: list[str],
    embeddings: list[list[float]],
    db_path: Path = DEFAULT_DB_PATH,
) -> dict:
    """在同一事务中原子写入文档元信息与全部切片向量（失败自动回滚，绝不留脏数据）。"""
    if not chunks or len(chunks) != len(embeddings):
        raise ValueError("切片数量与向量数量不匹配或为空")

    doc_id = uuid.uuid4().hex[:12]
    now = _now_iso()

    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents (id, filename, file_size, chunk_count, embedding_model, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (doc_id, filename, file_size, len(chunks), embedding_model, now),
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
        "filename": filename,
        "file_size": file_size,
        "chunk_count": len(chunks),
        "embedding_model": embedding_model,
        "created_at": now,
    }


def list_documents(db_path: Path = DEFAULT_DB_PATH) -> list[dict]:
    """查询知识库中所有已上传文档（按上传时间倒序）。"""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, filename, file_size, chunk_count, embedding_model, created_at
            FROM documents
            ORDER BY created_at DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def delete_document(doc_id: str, db_path: Path = DEFAULT_DB_PATH) -> bool:
    """删除文档（外键级联自动清空 doc_chunks 中对应的切片与向量）。"""
    with get_conn(db_path) as conn:
        cursor = conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
        return cursor.rowcount > 0


def get_all_chunks(db_path: Path = DEFAULT_DB_PATH) -> list[dict]:
    """加载全部文档切片及其二进制向量，附带所属文件名，用于混合检索。"""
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
            ORDER BY c.doc_id, c.chunk_index ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]
