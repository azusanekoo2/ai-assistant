"""在账号内显式启用语义检索，或确认用新模型替换已不兼容的索引。"""

import hashlib
import json
import math

from document_store import verified_text
from storage import get_conn
import upload_index
from vector_data import InvalidEmbedding, vector_blobs


class MissingDocument(Exception):
    """未找到可访问的资料。"""


def plan(user_id, doc, endpoint, model, batch_size, *, replace_existing=False):
    """校验用户看到的资料、模型配置与预计调用批次是否仍然一致，不能替代 SQL 鉴权。"""
    count = doc["chunk_count"]
    space = upload_index.space_id(endpoint, model)
    parts = [user_id, doc["id"], count, space, batch_size]
    if replace_existing:
        # 不能用关键词启用计划授权覆盖已有向量。每次成功替换后旧确认立即失效。
        parts.extend(["replace", doc["index_revision"], doc["embedding_model"]])
    details = json.dumps(parts).encode()
    return {
        **({"replace_existing": True, "previous_model": doc["embedding_model"]} if replace_existing else {}),
        "plan_id": hashlib.sha256(details).hexdigest(), "model": model,
        "chunk_count": count, "batches": math.ceil(count / batch_size),
    }


def prepare(user_id, doc_id, plan_id, endpoint, model, batch_size, db_path=None, *, replace_existing=False):
    """从本账号读出原有的有序切片，不重传、不重新解析文件。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        row = conn.execute(
            """SELECT d.id, d.user_id, d.filename, d.file_size, d.chunk_count, d.index_mode,
                      d.embedding_model, d.embedding_space, d.index_revision, d.created_at, u.source_key, u.file_key
               FROM documents d LEFT JOIN document_uploads u ON u.user_id = d.user_id AND u.doc_id = d.id
               WHERE d.user_id = ? AND d.id = ?""",
            (user_id, doc_id),
        ).fetchone()
        if not row:
            raise MissingDocument
        doc = dict(row)
        key = doc.pop("source_key")
        space = doc.pop("embedding_space")
        file_key = doc.pop("file_key")
        expected = plan(user_id, doc, endpoint, model, batch_size, replace_existing=replace_existing)
        if plan_id != expected["plan_id"]:
            raise upload_index.IndexConflict("索引或模型配置已改变，请刷新资料后重新确认")
        previous = (doc["index_mode"], doc.pop("index_revision"))
        compatible = space == upload_index.space_id(endpoint, model) and doc["embedding_model"] == model
        if replace_existing:
            if doc["index_mode"] != "hybrid" or compatible:
                raise upload_index.IndexConflict("当前资料无需重建索引，请刷新资料")
        elif doc["index_mode"] == "keyword":
            # 兼容升级前只有 source_key 的关键词资料。
            file_key = file_key or key
        elif compatible:
            return {**doc, "reused": True}, None, None
        else:
            raise upload_index.IndexConflict("替换已有向量前请重新核对并确认")
        try:
            chunks = list(verified_text(conn, user_id, doc_id, doc["chunk_count"]))
        except ValueError as exc:
            raise upload_index.IndexConflict(str(exc)) from None
    upload = upload_index.Upload.prepare(
        user_id, chunks, endpoint, model, filename=doc["filename"],
        source=upload_index.upgraded_key(file_key, endpoint, model), file_key=file_key,
        upgrade_id=doc_id, previous_index=previous,
    )
    return doc, chunks, upload


def publish(upload, chunks, embeddings, model, db_path=None):
    """仅改向量与索引。保留文档、切片、引用 ID 和并发重命名的结果。"""
    if not chunks or not embeddings or len(chunks) != len(embeddings):
        raise InvalidEmbedding("切片数量与向量数量不匹配")
    if not upload.upgrade_id or not upload.space or not upload.previous_index:
        raise upload_index.IndexConflict("缺少原文档信息，请重新确认")
    blobs = vector_blobs(embeddings)
    user_id, doc_id = upload.user_id, upload.upgrade_id
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute(
            """SELECT 1 FROM document_uploads u JOIN documents d
               ON d.user_id = u.user_id AND d.id = u.upgrade_id
               WHERE u.user_id = ? AND u.fingerprint = ? AND u.owner = ? AND u.upgrade_id = ?
                 AND d.index_mode = ? AND d.index_revision = ? AND d.chunk_count = ?""",
            (*upload.key, upload.owner, doc_id, *upload.previous_index, len(chunks)),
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
            """UPDATE documents SET embedding_model = ?, embedding_space = ?, index_mode = 'hybrid',
                      index_revision = index_revision + 1 WHERE user_id = ? AND id = ?""",
            (model, upload.space, user_id, doc_id),
        )
        # 新向量、来源和去重记录一起提交。失败时原向量和原去重状态一起保留。
        conn.execute("DELETE FROM document_uploads WHERE user_id = ? AND doc_id = ?", (user_id, doc_id))
        upload.publish(conn, doc_id)
        result = upload_index.get_status(conn, user_id, upload.upload_id)
        return {**result["document"], "reused": False}
