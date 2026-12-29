"""仅在用户确认后，把自己的关键词资料原位升级为语义检索。"""

import hashlib
import json
import math

from storage import get_conn
import upload_index
from vector_data import InvalidEmbedding, vector_blobs


class MissingDocument(Exception):
    """未找到可访问的资料。"""


def plan(user_id, doc, endpoint, model, batch_size):
    """校验用户看到的资料、模型配置与预计调用批次是否仍然一致，不能替代 SQL 鉴权。"""
    count = doc["chunk_count"]
    space = upload_index.space_id(endpoint, model)
    details = json.dumps([user_id, doc["id"], count, space, batch_size]).encode()
    return {
        "plan_id": hashlib.sha256(details).hexdigest(), "model": model,
        "chunk_count": count, "batches": math.ceil(count / batch_size),
    }


def prepare(user_id, doc_id, plan_id, endpoint, model, batch_size, db_path=None):
    """从本账号读出原有的有序切片，不重传、不重新解析文件。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        row = conn.execute(
            """SELECT d.id, d.user_id, d.filename, d.file_size, d.chunk_count, d.index_mode,
                      d.embedding_model, d.embedding_space, d.created_at, u.source_key
               FROM documents d LEFT JOIN document_uploads u ON u.user_id = d.user_id AND u.doc_id = d.id
               WHERE d.user_id = ? AND d.id = ?""",
            (user_id, doc_id),
        ).fetchone()
        if not row:
            raise MissingDocument
        doc = dict(row)
        key = doc.pop("source_key")
        space = doc.pop("embedding_space")
        if plan_id != plan(user_id, doc, endpoint, model, batch_size)["plan_id"]:
            raise upload_index.IndexConflict("索引配置已改变，请刷新资料后重新确认")
        if doc["index_mode"] != "keyword":
            if space == upload_index.space_id(endpoint, model) and doc["embedding_model"] == model:
                return {**doc, "reused": True}, None, None
            raise upload_index.IndexConflict("仅支持升级纯关键词资料，原索引保持不变")
        rows = conn.execute(
            """SELECT c.chunk_index, c.content FROM doc_chunks c JOIN documents d ON d.id = c.doc_id
               WHERE d.user_id = ? AND d.id = ? ORDER BY c.chunk_index""",
            (user_id, doc_id),
        )
        chunks = []
        for i, chunk in enumerate(rows, 1):
            if chunk["chunk_index"] != i:
                raise upload_index.IndexConflict("原文片段序号异常，已停止升级")
            chunks.append(chunk["content"])
        if not chunks or doc["chunk_count"] != len(chunks):
            raise upload_index.IndexConflict("原文片段数量有变化，请刷新资料")
    upload = upload_index.Upload.prepare(
        user_id, chunks, endpoint, model, filename=doc["filename"],
        source=upload_index.upgraded_key(key, endpoint, model), upgrade_id=doc_id,
    )
    return doc, chunks, upload


def publish(upload, chunks, embeddings, model, db_path=None):
    """仅改向量与索引。保留文档、切片、引用 ID 和并发重命名的结果。"""
    if not chunks or not embeddings or len(chunks) != len(embeddings):
        raise InvalidEmbedding("切片数量与向量数量不匹配")
    if not upload.upgrade_id or not upload.space:
        raise upload_index.IndexConflict("缺少原文档信息，请重新确认")
    blobs = vector_blobs(embeddings)
    user_id, doc_id = upload.user_id, upload.upgrade_id
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute(
            """SELECT 1 FROM document_uploads u JOIN documents d
               ON d.user_id = u.user_id AND d.id = u.upgrade_id
               WHERE u.user_id = ? AND u.fingerprint = ? AND u.owner = ? AND u.upgrade_id = ?
                 AND d.index_mode = 'keyword' AND d.chunk_count = ?""",
            (*upload.key, upload.owner, doc_id, len(chunks)),
        ).fetchone():
            raise upload_index.IndexConflict("资料已删除或处理任务已改变")
        params = (
            (blob, doc_id, i, content, user_id, doc_id)
            for i, (content, blob) in enumerate(zip(chunks, blobs, strict=True), 1)
        )
        updated = conn.executemany(
            """UPDATE doc_chunks SET embedding = ? WHERE doc_id = ? AND chunk_index = ? AND content = ?
               AND EXISTS (SELECT 1 FROM documents WHERE user_id = ? AND id = ?)""", params,
        )
        if updated.rowcount != len(chunks):
            raise upload_index.IndexConflict("原文已变化，已回滚索引升级")
        conn.execute(
            """UPDATE documents SET embedding_model = ?, embedding_space = ?, index_mode = 'hybrid'
               WHERE user_id = ? AND id = ?""",
            (model, upload.space, user_id, doc_id),
        )
        # 这里只替换原有的关键词去重记录，任何一步失败都会回滚。
        conn.execute("DELETE FROM document_uploads WHERE user_id = ? AND doc_id = ?", (user_id, doc_id))
        upload.publish(conn, doc_id)
        result = upload_index.get_status(conn, user_id, upload.upload_id)
        return {**result["document"], "reused": False}
