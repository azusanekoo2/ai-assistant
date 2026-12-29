"""用户级文档去重。短事务认领任务，向量化期间不持有 SQLite 写锁。"""

from dataclasses import dataclass
import hashlib
import json
import sqlite3
import time
import uuid

LEASE_SECONDS = 120

SCHEMA = """
CREATE TABLE IF NOT EXISTS document_uploads (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    doc_id TEXT UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
    owner TEXT,
    expires_at REAL,
    PRIMARY KEY (user_id, fingerprint),
    CHECK ((doc_id IS NULL AND owner IS NOT NULL AND expires_at IS NOT NULL)
        OR (doc_id IS NOT NULL AND owner IS NULL AND expires_at IS NULL))
);
"""


@dataclass(frozen=True)
class Upload:
    user_id: str
    fingerprint: str
    owner: str

    @classmethod
    def prepare(cls, user_id, chunks, endpoint, model):
        # 按实际发给模型的有序切片计算，保留切片边界，排除文件名和密钥。
        data = json.dumps([endpoint, model, chunks], ensure_ascii=False).encode()
        return cls(user_id, hashlib.sha256(data).hexdigest(), uuid.uuid4().hex)

    @property
    def key(self):
        return (self.user_id, self.fingerprint)

    def claim(self, conn: sqlite3.Connection) -> dict | None:
        """返回已有文档，或认领成功时返回 None。已有任务运行时抛出 Pending。"""
        row = conn.execute(
            """SELECT u.doc_id, u.expires_at, d.filename, d.file_size, d.chunk_count,
                      d.embedding_model, d.created_at
               FROM document_uploads u LEFT JOIN documents d
                 ON d.id = u.doc_id AND d.user_id = u.user_id
               WHERE u.user_id = ? AND u.fingerprint = ?""", self.key
        ).fetchone()
        now = time.time()
        if row:
            if row["doc_id"] is not None:
                if row["filename"] is None:
                    raise RuntimeError("文档索引异常")
                doc = dict(row)
                doc.pop("expires_at")
                doc.update(id=doc.pop("doc_id"), user_id=self.user_id, reused=True)
                return doc
            if row["expires_at"] > now:
                raise Pending

        # 并发首次认领或接管过期任务时，最终归属由原子写入决定。
        changed = conn.execute(
            """INSERT INTO document_uploads(user_id, fingerprint, owner, expires_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id, fingerprint) DO UPDATE
               SET owner = excluded.owner, expires_at = excluded.expires_at
               WHERE doc_id IS NULL AND expires_at <= ?""",
            (*self.key, self.owner, now + LEASE_SECONDS, now),
        ).rowcount
        if not changed:
            raise Pending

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
               WHERE user_id = ? AND fingerprint = ? AND owner = ?""",
            (doc_id, *self.key, self.owner),
        ).rowcount:
            raise RuntimeError("上传任务已被接管，请刷新文档列表")

    def release(self, conn):
        conn.execute(
            "DELETE FROM document_uploads WHERE user_id = ? AND fingerprint = ? AND owner = ?",
            (*self.key, self.owner),
        )


class Pending(Exception):
    """已有其他请求正在向量化相同内容。"""
