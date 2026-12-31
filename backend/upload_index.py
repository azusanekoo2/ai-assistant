"""用户级文档去重。短事务认领任务，向量化期间不持有 SQLite 写锁。"""

from dataclasses import dataclass, field
import hashlib
import json
import os
import sqlite3
import time
import uuid

from pdf_origin import Origin

LEASE_SECONDS = 120
RETRY_SECONDS = 5
# 每份资料额外保留的文件摘要上限。原始预检键单独存放，不受淘汰影响。
MAX_FILE_ALIASES = 16
# 提取器或切片规则改变时更新，确保旧的原文件快速命中不会绕过新规则。
PARSER_REVISION = "text-pdf-v1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS document_uploads (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    doc_id TEXT UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
    owner TEXT,
    expires_at REAL,
    upload_id TEXT,
    upgrade_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
    source_key TEXT,
    file_key TEXT,
    pending_filename TEXT,
    total_chunks INTEGER NOT NULL DEFAULT 0,
    processed_chunks INTEGER NOT NULL DEFAULT 0,
    started_at REAL,
    PRIMARY KEY (user_id, fingerprint),
    CHECK ((doc_id IS NULL AND owner IS NOT NULL AND expires_at IS NOT NULL)
        OR (doc_id IS NOT NULL AND owner IS NULL AND expires_at IS NULL))
);
"""

# 公开查询 ID 与指纹、写入租约分离。完成时保留，失败或被接管时失效。
_LOOKUP = """
    SELECT u.upload_id, u.doc_id, u.upgrade_id, u.expires_at, u.source_key, u.file_key, u.total_chunks, u.processed_chunks,
           d.filename, d.file_size, d.chunk_count,
           d.embedding_model, d.index_mode, d.created_at
    FROM document_uploads u LEFT JOIN documents d
      ON d.id = u.doc_id AND d.user_id = u.user_id
    WHERE u.user_id = ?
"""


def initialize(conn: sqlite3.Connection) -> None:
    conn.execute(SCHEMA)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS document_file_aliases (
            seq INTEGER PRIMARY KEY,
            user_id TEXT NOT NULL,
            doc_id TEXT NOT NULL,
            file_key TEXT NOT NULL,
            FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE,
            UNIQUE (user_id, file_key, doc_id)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_doc_aliases ON document_file_aliases(user_id, doc_id, seq)")
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(document_uploads)")}
    for name, definition in {
        "upload_id": "TEXT", "source_key": "TEXT", "file_key": "TEXT",
        "upgrade_id": "TEXT REFERENCES documents(id) ON DELETE CASCADE", "pending_filename": "TEXT",
        "total_chunks": "INTEGER NOT NULL DEFAULT 0", "processed_chunks": "INTEGER NOT NULL DEFAULT 0",
        "started_at": "REAL",
    }.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE document_uploads ADD COLUMN {name} {definition}")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_upload_upgrade "
        "ON document_uploads(user_id, upgrade_id) WHERE upgrade_id IS NOT NULL"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_upload_source "
        "ON document_uploads(user_id, source_key) WHERE source_key IS NOT NULL"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_upload_pending "
        "ON document_uploads(user_id, expires_at) WHERE doc_id IS NULL"
    )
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
    # 显式选择字段，内部租约、摘要和任务编号都不属于文档元数据。
    return {
        "id": row["doc_id"], "user_id": user_id, "reused": True,
        **{k: row[k] for k in ("filename", "file_size", "chunk_count", "embedding_model", "index_mode", "created_at")},
    }


def _status(row, user_id):
    if not row:
        return None
    if row["doc_id"] is not None:
        if row["filename"] is None:
            return None
        return {"status": "completed", "document": _document(row, user_id)}
    if row["expires_at"] <= time.time():
        return {"status": "expired"}
    state = {"status": "pending"}
    if row["total_chunks"] > 1:
        state.update(total_chunks=row["total_chunks"], processed_chunks=row["processed_chunks"])
    return state


def get_status(conn: sqlite3.Connection, user_id: str, upload_id: str) -> dict | None:
    """查询不会续租、接管、重传或调用模型。已删除和不属于当前用户的任务均不可见。"""
    row = conn.execute(_LOOKUP + " AND u.upload_id = ?", (user_id, upload_id)).fetchone()
    return _status(row, user_id)


def lookup_source(conn, user_id, key):
    """只读查找此前由服务端计算过的文件摘要。绝不根据客户端输入认领任务。"""
    row = conn.execute(
        _LOOKUP + " AND u.source_key = ? ORDER BY u.doc_id IS NULL, u.started_at DESC LIMIT 1",
        (user_id, key),
    ).fetchone()
    result = _status(row, user_id)
    if not result or result["status"] == "expired":
        return {"status": "missing"}
    if result["status"] == "pending":
        result["upload_id"] = row["upload_id"]
    return result


def lookup_alias(conn, user_id, file_key, endpoint, model, *, keyword_only):
    """只读查找已经完整解析过的其他文件版本。按当前索引过滤，升级后自动跟随原文档。"""
    query = _LOOKUP + """
        AND u.doc_id IN (SELECT doc_id FROM document_file_aliases WHERE user_id = ? AND file_key = ?)
        AND d.index_mode = ?
    """
    params = (user_id, user_id, file_key, "keyword" if keyword_only else "hybrid")
    if not keyword_only:
        query += " AND d.embedding_space = ? AND d.embedding_model = ?"
        params += (space_id(endpoint, model), model)
    row = conn.execute(query, params).fetchone()
    return _status(row, user_id) or {"status": "missing"}


def list_pending(conn, user_id):
    """页面重载后可重新订阅的本账号任务。不暴露文件字节、指纹或租约。"""
    return [{k: row[k] for k in row.keys() if row[k] is not None} for row in conn.execute(
        """SELECT upload_id, pending_filename AS filename, processed_chunks, total_chunks, upgrade_id
           FROM document_uploads
           WHERE user_id = ? AND doc_id IS NULL AND expires_at > ?
             AND upload_id IS NOT NULL AND pending_filename IS NOT NULL
           ORDER BY started_at DESC LIMIT 100""",
        (user_id, time.time()),
    )]


class IndexConflict(Exception):
    """同一账号有冲突任务或目标已改变，调用方必须重新检查。"""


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


def _chunk_fingerprint(source, chunks):
    """流式生成与 json.dumps([*source, chunks], ensure_ascii=False) 完全相同的字节。"""
    encoder = json.JSONEncoder(ensure_ascii=False)
    prefix = encoder.encode(source)[:-1] + ", ["
    digest = hashlib.sha256(prefix.encode())
    for index, chunk in enumerate(chunks):
        if index:
            digest.update(b", ")
        digest.update(encoder.encode(chunk).encode())
    digest.update(b"]]")
    return digest.hexdigest()


def fingerprint(endpoint, model, chunks):
    return _chunk_fingerprint(_source(endpoint, model), chunks)


# 单元素列表与向量指纹的两或三元素来源不同，且不依赖密钥、端点和模型配置。
_KEYWORD_SOURCE = ["keyword-only-v1"]


def content_fingerprint(chunks):
    """与关键词入库共用相同的有序内容指纹，不受向量服务、模型和版本变化影响。"""
    return _chunk_fingerprint(_KEYWORD_SOURCE, chunks)


def source_key(user_id, endpoint, model, kind, size, sha256, *, keyword_only=False):
    source = _KEYWORD_SOURCE if keyword_only else _source(endpoint, model)
    return _digest([PARSER_REVISION, user_id, source, kind, size, sha256])


def upgraded_key(keyword_key, endpoint, model):
    """首次导入未保存原文件。使用服务端已有的关键词文件摘要匹配升级后的上传。"""
    if not keyword_key:
        return None
    return _digest(["semantic-upgrade-v1", keyword_key, _source(endpoint, model)])


@dataclass(frozen=True)
class Upload:
    user_id: str
    fingerprint: str
    owner: str
    space: str | None
    total_chunks: int
    upload_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    filename: str | None = None
    source: str | None = None
    upgrade_id: str | None = None
    # 中性摘要也绑定账号与解析器，切换向量服务后可重算预检键，不保存原始文件。
    file_key: str | None = None
    previous_index: tuple[str, int] | None = None
    origin: Origin | None = None

    @classmethod
    def prepare(cls, user_id, chunks, endpoint, model, *, filename=None, source=None, keyword_only=False,
                upgrade_id=None, file_key=None, previous_index=None, origin=None):
        # 按实际发给模型的有序切片计算，保留切片边界，排除文件名和密钥。
        digest = (content_fingerprint(chunks) if keyword_only
                  else fingerprint(endpoint, model, chunks))
        space = None if keyword_only else space_id(endpoint, model)
        return cls(user_id, digest, uuid.uuid4().hex, space, len(chunks),
                   filename=filename, source=source, upgrade_id=upgrade_id,
                   file_key=file_key, previous_index=previous_index, origin=origin)

    @property
    def key(self):
        return (self.user_id, self.fingerprint)

    def review_id(self, batch_size):
        """用户、名称、解析器、原始字节、切片、方式与向量批次绑定到同一次检查。"""
        return _digest(["review-v1", self.user_id, self.filename, self.source, self.fingerprint,
                        self.total_chunks, batch_size if self.space else 0])

    def preview(self, conn):
        """只读检查现有索引，过期条目由正式提交时的原子认领处理。"""
        row = conn.execute(_LOOKUP + " AND u.fingerprint = ?", self.key).fetchone()
        result = _status(row, self.user_id)
        if not result or result["status"] == "expired":
            return {"status": "new"}
        if result["status"] == "completed":
            doc = result["document"]
            return {"status": "completed", "filename": doc["filename"], "id": doc["id"]}
        return {"status": "pending"}

    def review_group(self):
        # 仅供当前账号比较本批实际切片，不透出跨账号相同的内容指纹。
        return _digest(["review-group-v1", self.user_id, self.fingerprint])

    def _guard_upgrade(self, conn, row, now):
        # 在同一个短写事务里重新检查归属、文档状态和并发升级。模型调用在事务外。
        if row and row["doc_id"] is not None:
            if row["doc_id"] == self.upgrade_id:
                return
            raise IndexConflict("已有相同内容的语义索引，当前资料保持不变")
        if row and row["expires_at"] > now and row["upgrade_id"] != self.upgrade_id:
            raise IndexConflict("相同内容正在上传，请在完成后检查资料库")
        if not self.previous_index or not conn.execute(
            "SELECT 1 FROM documents WHERE user_id = ? AND id = ? AND index_mode = ? AND index_revision = ?",
            (self.user_id, self.upgrade_id, *self.previous_index),
        ).fetchone():
            raise IndexConflict("资料状态已变化，请重新打开")
        conn.execute(
            "DELETE FROM document_uploads WHERE user_id = ? AND upgrade_id = ? AND expires_at <= ?",
            (self.user_id, self.upgrade_id, now),
        )
        if conn.execute(
            "SELECT 1 FROM document_uploads WHERE user_id = ? AND upgrade_id = ? AND fingerprint <> ?",
            (self.user_id, self.upgrade_id, self.fingerprint),
        ).fetchone():
            raise IndexConflict("该资料正在建立另一份语义索引")

    def _reuse(self, conn, row):
        doc = _document(row, self.user_id)
        if self.upgrade_id or not self.source:
            return doc
        doc_id = row["doc_id"]
        if not row["source_key"] or (self.file_key and not row["file_key"]):
            # 旧版索引只在服务端重算切片且指纹相同时补记摘要，不改首份预检键。
            original = row["source_key"] if self.space is None else None
            conn.execute(
                """UPDATE document_uploads SET source_key = COALESCE(source_key, ?),
                          file_key = COALESCE(file_key, ?)
                   WHERE user_id = ? AND fingerprint = ? AND doc_id = ?""",
                (self.source, original or self.file_key, *self.key, doc_id),
            )
        if self.file_key and self.file_key != row["file_key"] and row["source_key"] != self.source:
            # 与写入同时核对账号、指纹及归属，防止并发删除或升级后留下过期关系。
            inserted = conn.execute(
                """INSERT INTO document_file_aliases(user_id, doc_id, file_key)
                   SELECT u.user_id, u.doc_id, ? FROM document_uploads u
                   JOIN documents d ON d.user_id = u.user_id AND d.id = u.doc_id
                   WHERE u.user_id = ? AND u.fingerprint = ? AND u.doc_id = ? AND u.source_key <> ?
                   ON CONFLICT(user_id, file_key, doc_id) DO NOTHING""",
                (self.file_key, *self.key, doc_id, self.source),
            ).rowcount
            if inserted:
                conn.execute(
                    """DELETE FROM document_file_aliases WHERE user_id = ? AND doc_id = ?
                       AND seq IN (SELECT seq FROM document_file_aliases
                                   WHERE user_id = ? AND doc_id = ? ORDER BY seq DESC LIMIT -1 OFFSET ?)""",
                    (self.user_id, doc_id, self.user_id, doc_id, MAX_FILE_ALIASES),
                )
        return doc

    def claim(self, conn: sqlite3.Connection) -> dict | None:
        """返回已有文档，或认领成功时返回 None。已有任务运行时抛出 Pending。"""
        if self.upgrade_id and not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        lookup = _LOOKUP + " AND u.fingerprint = ?"
        row = conn.execute(lookup, self.key).fetchone()
        now = time.time()
        if self.upgrade_id:
            self._guard_upgrade(conn, row, now)
        if row:
            if row["doc_id"] is not None:
                return self._reuse(conn, row)
            if row["expires_at"] > now:
                raise Pending(row["upload_id"])

        # 并发首次认领或接管过期任务时，最终归属由原子写入决定。
        changed = conn.execute(
            """INSERT INTO document_uploads(
                   user_id, fingerprint, owner, expires_at, upload_id, source_key, file_key,
                   pending_filename, total_chunks, started_at, upgrade_id
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(user_id, fingerprint) DO UPDATE SET
                   owner = excluded.owner, expires_at = excluded.expires_at,
                   upload_id = excluded.upload_id, source_key = excluded.source_key, file_key = excluded.file_key,
                   pending_filename = excluded.pending_filename, total_chunks = excluded.total_chunks,
                   started_at = excluded.started_at, processed_chunks = 0, upgrade_id = excluded.upgrade_id
               WHERE doc_id IS NULL AND expires_at <= ?""",
            (*self.key, self.owner, now + LEASE_SECONDS, self.upload_id, self.source, self.file_key,
             self.filename, self.total_chunks, now, self.upgrade_id, now),
        ).rowcount
        if not changed:
            # 首次读取与写入之间已有其他请求认领或完成。此时仍在写事务中。
            row = conn.execute(lookup, self.key).fetchone()
            if row["doc_id"] is not None:
                return self._reuse(conn, row)
            raise Pending(row["upload_id"])

    def renew(self, conn):
        return conn.execute(
            """UPDATE document_uploads SET expires_at = ?
               WHERE user_id = ? AND fingerprint = ? AND owner = ?""",
            (time.time() + LEASE_SECONDS, *self.key, self.owner),
        ).rowcount

    def progress(self, conn, completed):
        return conn.execute(
            """UPDATE document_uploads SET processed_chunks = ?, expires_at = ?
               WHERE user_id = ? AND fingerprint = ? AND owner = ?
                 AND ? BETWEEN processed_chunks AND total_chunks""",
            (completed, time.time() + LEASE_SECONDS, *self.key, self.owner, completed),
        ).rowcount

    def publish(self, conn, doc_id):
        # 与文档和切片写入同一事务，旧任务在被接管后不能发布过时结果。
        if not conn.execute(
            """UPDATE document_uploads SET doc_id = ?, owner = NULL, expires_at = NULL,
                   pending_filename = NULL, total_chunks = 0, processed_chunks = 0, upgrade_id = NULL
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
