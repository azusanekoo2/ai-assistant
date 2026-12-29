"""用户级文档去重。短事务认领任务，向量化期间不持有 SQLite 写锁。"""

from dataclasses import dataclass
import hashlib
import json
import os
import sqlite3
import time
import uuid

LEASE_SECONDS = 120
RETRY_SECONDS = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS document_uploads (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    doc_id TEXT UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
    owner TEXT,
    expires_at REAL,
    upload_id TEXT,
    PRIMARY KEY (user_id, fingerprint),
    CHECK ((doc_id IS NULL AND owner IS NOT NULL AND expires_at IS NOT NULL)
        OR (doc_id IS NOT NULL AND owner IS NULL AND expires_at IS NULL))
);
"""

# 公开查询 ID 与指纹、写入租约分离。完成时保留，失败或被接管时失效。
_LOOKUP = """
    SELECT u.upload_id, u.doc_id, u.expires_at, d.filename, d.file_size, d.chunk_count,
           d.embedding_model, d.created_at
    FROM document_uploads u LEFT JOIN documents d
      ON d.id = u.doc_id AND d.user_id = u.user_id
    WHERE u.user_id = ?
"""


def initialize(conn: sqlite3.Connection) -> None:
    conn.execute(SCHEMA)
    if "upload_id" not in {r["name"] for r in conn.execute("PRAGMA table_info(document_uploads)")}:
        conn.execute("ALTER TABLE document_uploads ADD COLUMN upload_id TEXT")
    conn.execute(
        "UPDATE document_uploads SET upload_id = lower(hex(randomblob(16))) "
        "WHERE upload_id IS NULL AND doc_id IS NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_upload_status "
        "ON document_uploads(user_id, upload_id) WHERE upload_id IS NOT NULL"
    )


def _document(row, user_id):
    if row["filename"] is None:
        raise RuntimeError("文档索引异常")
    doc = dict(row)
    doc.pop("expires_at")
    doc.pop("upload_id")
    doc.update(id=doc.pop("doc_id"), user_id=user_id, reused=True)
    return doc


def get_status(conn: sqlite3.Connection, user_id: str, upload_id: str) -> dict | None:
    """查询不会续租、接管、重传或调用模型。已删除和不属于当前用户的任务均不可见。"""
    row = conn.execute(_LOOKUP + " AND u.upload_id = ?", (user_id, upload_id)).fetchone()
    if not row:
        return None
    if row["doc_id"] is not None:
        if row["filename"] is None:
            return None
        return {"status": "completed", "document": _document(row, user_id)}
    return {"status": "pending" if row["expires_at"] > time.time() else "expired"}


class Pending(Exception):
    """已有其他请求正在向量化相同内容。"""

    def __init__(self, upload_id):
        self.upload_id = upload_id


def _source(endpoint, model):
    # 版本为空时严格保留 a4028ec 指纹的 JSON 结构，避免升级后重复计费。
    revision = os.getenv("EMBEDDING_REVISION", "").strip()
    return [endpoint, model, revision] if revision else [endpoint, model]


def _digest(parts):
    data = json.dumps(parts, ensure_ascii=False).encode()
    return hashlib.sha256(data).hexdigest()


def space_id(endpoint, model):
    """只保存向量空间摘要，避免端点地址或查询参数进入公开元数据。"""
    return _digest(_source(endpoint, model))


def fingerprint(endpoint, model, chunks):
    return _digest([*_source(endpoint, model), chunks])


@dataclass(frozen=True)
class Upload:
    user_id: str
    fingerprint: str
    owner: str
    space: str

    @classmethod
    def prepare(cls, user_id, chunks, endpoint, model):
        # 按实际发给模型的有序切片计算，保留切片边界，排除文件名和密钥。
        return cls(user_id, fingerprint(endpoint, model, chunks), uuid.uuid4().hex,
                   space_id(endpoint, model))

    @property
    def key(self):
        return (self.user_id, self.fingerprint)

    def claim(self, conn: sqlite3.Connection) -> dict | None:
        """返回已有文档，或认领成功时返回 None。已有任务运行时抛出 Pending。"""
        lookup = _LOOKUP + " AND u.fingerprint = ?"
        row = conn.execute(lookup, self.key).fetchone()
        now = time.time()
        if row:
            if row["doc_id"] is not None:
                return _document(row, self.user_id)
            if row["expires_at"] > now:
                raise Pending(row["upload_id"])

        # 并发首次认领或接管过期任务时，最终归属由原子写入决定。
        changed = conn.execute(
            """INSERT INTO document_uploads(user_id, fingerprint, owner, expires_at, upload_id)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(user_id, fingerprint) DO UPDATE SET
                   owner = excluded.owner, expires_at = excluded.expires_at,
                   upload_id = excluded.upload_id
               WHERE doc_id IS NULL AND expires_at <= ?""",
            (*self.key, self.owner, now + LEASE_SECONDS, uuid.uuid4().hex, now),
        ).rowcount
        if not changed:
            # 首次读取与写入之间已有其他请求认领或完成。此时仍在写事务中。
            row = conn.execute(lookup, self.key).fetchone()
            if row["doc_id"] is not None:
                return _document(row, self.user_id)
            raise Pending(row["upload_id"])

    def renew(self, conn):
        return conn.execute(
            """UPDATE document_uploads SET expires_at = ?
               WHERE user_id = ? AND fingerprint = ? AND owner = ?""",
            (time.time() + LEASE_SECONDS, *self.key, self.owner),
        ).rowcount

    def publish(self, conn, doc_id):
        # 与文档和切片写入同一事务，旧任务在被接管后不能发布过时结果。
        if not conn.execute(
            """UPDATE document_uploads SET doc_id = ?, owner = NULL, expires_at = NULL
               WHERE user_id = ? AND fingerprint = ? AND owner = ?
                 AND EXISTS (SELECT 1 FROM documents WHERE id = ? AND user_id = ?)""",
            (doc_id, *self.key, self.owner, doc_id, self.user_id),
        ).rowcount:
            raise RuntimeError("上传任务已被接管，请刷新文档列表")

    def release(self, conn):
        conn.execute(
            "DELETE FROM document_uploads WHERE user_id = ? AND fingerprint = ? AND owner = ?",
            (*self.key, self.owner),
        )
