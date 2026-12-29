"""只在指定账号范围内存取知识库文档与切片。"""

from pathlib import Path
import uuid

from vector_data import checked_vector
from storage import get_conn, now_iso
import upload_index

# ==================== 知识库文档与向量切片 CRUD（按 user_id 严格隔离） ====================


def create_document_with_chunks(
    user_id: str,
    filename: str,
    file_size: int,
    embedding_model: str,
    chunks: list[str],
    embeddings: list[list[float]],
    db_path: Path | None = None,
    *,
    upload: upload_index.Upload | None = None,
) -> dict:
    """在同一事务中原子写入指定用户的文档元信息与全部切片向量（失败自动回滚）。"""
    if not chunks or len(chunks) != len(embeddings):
        raise ValueError("切片数量与向量数量不匹配或为空")

    # 在写事务前完成转换和校验，避免大文件长时间占用写锁。
    vectors = []
    for values in embeddings:
        vectors.append(checked_vector(values, vectors[0].size if vectors else None))
    doc_id = uuid.uuid4().hex[:12]
    now = now_iso()

    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents (
                id, user_id, filename, file_size, chunk_count, embedding_model, embedding_space, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (doc_id, user_id, filename, file_size, len(chunks), embedding_model,
             upload.space if upload else None, now),
        )

        # 将每个向量转成紧凑的 float32 二进制字节（BLOB），省空间且读取极快
        chunk_rows = (
            (doc_id, index, text, vector.tobytes())
            for index, (text, vector) in enumerate(zip(chunks, vectors), 1)
        )
        conn.executemany(
            """
            INSERT INTO doc_chunks (doc_id, chunk_index, content, embedding)
            VALUES (?, ?, ?, ?)
            """,
            chunk_rows,
        )
        if upload:
            upload.publish(conn, doc_id)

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


def restore_legacy_spaces(conn, user_id: str, endpoint: str, model: str) -> None:
    """原去重版只存指纹。以本账号有序切片重算并匹配后，才补记来源，不触发模型。"""
    rows = conn.execute(
        """SELECT d.id, u.fingerprint FROM documents d
           JOIN document_uploads u ON u.doc_id = d.id AND u.user_id = d.user_id
           WHERE d.user_id = ? AND d.embedding_space IS NULL AND d.embedding_model = ?""",
        (user_id, model),
    ).fetchall()
    for row in rows:
        contents = conn.execute(
            """SELECT c.content FROM doc_chunks c JOIN documents d ON d.id = c.doc_id
               WHERE d.user_id = ? AND d.id = ? ORDER BY c.chunk_index""",
            (user_id, row["id"]),
        )
        if upload_index.fingerprint(endpoint, model, [c[0] for c in contents]) == row["fingerprint"]:
            conn.execute(
                """UPDATE documents SET embedding_space = ?
                   WHERE user_id = ? AND id = ? AND embedding_space IS NULL""",
                (upload_index.space_id(endpoint, model), user_id, row["id"]),
            )


def has_vectors(user_id, endpoint, model, db_path=None):
    with get_conn(db_path) as conn:
        restore_legacy_spaces(conn, user_id, endpoint, model)
        return bool(conn.execute(
            """SELECT 1 FROM documents
               WHERE user_id = ? AND embedding_space = ? AND embedding_model = ? LIMIT 1""",
            (user_id, upload_index.space_id(endpoint, model), model),
        ).fetchone())
