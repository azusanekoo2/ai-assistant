"""只在指定账号范围内存取知识库文档与切片。"""

from itertools import groupby, islice, repeat
from pathlib import Path
import uuid

from vector_data import StagedVectors, vector_blobs
from storage import get_conn, now_iso, scope_clause
import bookmark_store
import pdf_origin
import document_listing
from document_listing import list_documents, search_documents
import upload_index

# ==================== 知识库文档与向量切片 CRUD（按 user_id 严格隔离） ====================


def create_document_with_chunks(
    user_id: str,
    filename: str,
    file_size: int,
    embedding_model: str,
    chunks: list[str],
    embeddings: list | StagedVectors | None,
    db_path: Path | None = None,
    *,
    upload: upload_index.Upload | None = None,
) -> dict:
    """在同一事务中原子写入指定用户的文档元信息与全部切片向量（失败自动回滚）。"""
    if not chunks:
        raise ValueError("切片为空")
    keyword_only = upload is not None and upload.space is None
    if keyword_only:
        if embeddings is not None or embedding_model:
            raise ValueError("关键词模式不能写入向量")
        # 兼容既有 NOT NULL 列。空 BLOB 表示从未向量化，不参与语义排名。
        vectors = repeat(b"", len(chunks))
    else:
        if embeddings is None or len(chunks) != len(embeddings):
            raise ValueError("切片数量与向量数量不匹配")
        vectors = vector_blobs(embeddings)
    mode = "keyword" if keyword_only else "hybrid"
    doc_id = uuid.uuid4().hex[:12]
    now = now_iso()

    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents (
                id, user_id, filename, file_size, chunk_count, embedding_model, embedding_space, index_mode, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (doc_id, user_id, filename, file_size, len(chunks), embedding_model,
             upload.space if upload else None, mode, now),
        )

        # 将每个向量转成紧凑的 float32 二进制字节（BLOB），省空间且读取极快
        chunk_rows = (
            (doc_id, index, text, blob)
            for index, (text, blob) in enumerate(zip(chunks, vectors, strict=True), 1)
        )
        conn.executemany(
            """
            INSERT INTO doc_chunks (doc_id, chunk_index, content, embedding)
            VALUES (?, ?, ?, ?)
            """,
            chunk_rows,
        )
        if upload:
            if upload.origin:
                upload.origin.write(conn, user_id, doc_id)
            upload.publish(conn, doc_id)

    return {
        "id": doc_id,
        "user_id": user_id,
        "filename": filename,
        "file_size": file_size,
        "chunk_count": len(chunks),
        "embedding_model": embedding_model,
        "index_mode": mode,
        "created_at": now,
    }


def delete_document(
    doc_id: str,
    user_id: str,
    db_path: Path | None = None,
    *,
    bookmark_revision: int | None = None,
) -> bool:
    """删除本人文档及其片段。有收藏时只接受已核对的最新版本。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        state = bookmark_store.summary(conn, user_id, doc_id)
        if state is None:
            return False
        if (state or bookmark_revision is not None) and bookmark_revision != state.get("bookmark_revision"):
            raise bookmark_store.BookmarkConflict("文档收藏已变化，请刷新并确认是否同时删除收藏与备注")
        # 阶段 3 旧表可能没有声明外键，显式按所有权清理，和文档删除同事务。
        conn.execute(
            "DELETE FROM doc_chunks WHERE doc_id IN (SELECT id FROM documents WHERE id = ? AND user_id = ?)",
            (doc_id, user_id),
        )
        # 删除文件会级联移除组成员。同步推进版本，拒绝其他标签页基于旧选择的覆盖。
        conn.execute(
            """UPDATE document_groups SET revision = revision + 1, updated_at = ?
               WHERE user_id = ? AND id IN (
                   SELECT group_id FROM document_group_members WHERE user_id = ? AND doc_id = ?
               )""", (now_iso(), user_id, user_id, doc_id),
        )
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


def restore_legacy_spaces(conn, user_id: str, endpoint: str, model: str, document_ids=None) -> None:
    """原去重版只存指纹。以本账号有序切片重算并匹配后，才补记来源，不触发模型。"""
    rows = conn.execute(
        """SELECT d.id, u.fingerprint FROM documents d
           JOIN document_uploads u ON u.doc_id = d.id AND u.user_id = d.user_id
           WHERE d.user_id = ? AND d.embedding_space IS NULL AND d.index_mode = 'hybrid' AND d.embedding_model = ?""" + scope_clause(document_ids),
        (user_id, model, *(document_ids or [])),
    ).fetchall()
    for row in rows:
        contents = conn.execute(
            """SELECT c.content FROM doc_chunks c JOIN documents d ON d.id = c.doc_id
               WHERE d.user_id = ? AND d.id = ? ORDER BY c.chunk_index""",
            (user_id, row["id"]),
        )
        if upload_index.fingerprint(endpoint, model, (c[0] for c in contents)) == row["fingerprint"]:
            conn.execute(
                """UPDATE documents SET embedding_space = ?
                   WHERE user_id = ? AND id = ? AND embedding_space IS NULL""",
                (upload_index.space_id(endpoint, model), user_id, row["id"]),
            )


def has_vectors(user_id, endpoint, model, db_path=None, document_ids=None):
    with get_conn(db_path) as conn:
        restore_legacy_spaces(conn, user_id, endpoint, model, document_ids)
        return bool(conn.execute(
            """SELECT 1 FROM documents d
               WHERE user_id = ? AND index_mode = 'hybrid' AND embedding_space = ? AND embedding_model = ?"""
            + scope_clause(document_ids) + " LIMIT 1",
            (user_id, upload_index.space_id(endpoint, model), model, *(document_ids or [])),
        ).fetchone())


def read_chunks(user_id, doc_id, *, endpoint, model, page=1, size=6, query="", db_path=None):
    """在同一快照下返回元信息和有界的纯文本页。切片编号始终沿用原始引用编号。"""
    query = query.strip()
    with get_conn(db_path) as conn:
        restore_legacy_spaces(conn, user_id, endpoint, model, [doc_id])
        if not conn.in_transaction:
            conn.execute("BEGIN")
        row = conn.execute(
            """SELECT id, filename, file_size, chunk_count, embedding_model, index_mode, created_at,
                      embedding_space, index_revision FROM documents WHERE user_id = ? AND id = ?""",
            (user_id, doc_id),
        ).fetchone()
        if not row:
            return None
        doc = dict(row)
        space = doc.pop("embedding_space")
        doc["index_compatible"] = (doc["index_mode"] == "hybrid" and space == upload_index.space_id(endpoint, model)
                                   and doc["embedding_model"] == model)
        where = """FROM doc_chunks c JOIN documents d ON d.id = c.doc_id
                   WHERE d.user_id = ? AND d.id = ?"""
        params = [user_id, doc_id]
        if query:
            where += " AND instr(lower(c.content), lower(?)) > 0"
            params.append(query)
        total = conn.execute("SELECT count(*) " + where, params).fetchone()[0]
        rows = conn.execute(
            "SELECT c.chunk_index, c.content " + where + " ORDER BY c.chunk_index LIMIT ? OFFSET ?",
            (*params, size, (page - 1) * size),
        )
        chunks = [dict(r) for r in rows]
        if doc["filename"].lower().endswith(".pdf"):
            count = pdf_origin.page_count(conn, user_id, doc_id)
            if count:
                doc["pdf_page_count"] = count
                pdf_origin.annotate(conn, user_id, chunks, doc_id)
        return {
            "document": doc, "chunks": chunks,
            "bookmarks": bookmark_store.markers(conn, user_id, doc_id, [r["chunk_index"] for r in chunks]),
            "total": total, "page": page, "size": size,
        }


def rename_document(user_id, doc_id, filename, db_path=None):
    """仅更新展示名称。文档 ID、原索引和旧对话中的引用快照保持不变。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        original = conn.execute(
            "SELECT filename FROM documents WHERE user_id = ? AND id = ?", (user_id, doc_id)
        ).fetchone()
        if not original:
            return None
        filename = filename.strip()
        if (not filename or len(filename) > 180 or "/" in filename or "\\" in filename
                or any(not char.isprintable() for char in filename)):
            raise ValueError("请输入不含路径或控制字符的文件名，最长 180 字")
        suffix = Path(original["filename"]).suffix.lower()
        if Path(filename).suffix.lower() != suffix or not Path(filename).stem.strip(". "):
            raise ValueError("请保留原文件扩展名并填写名称")
        conn.execute(
            "UPDATE documents SET filename = ? WHERE user_id = ? AND id = ?", (filename, user_id, doc_id)
        )
        return {"id": doc_id, "filename": filename}


def has_documents(user_id, db_path=None):
    with get_conn(db_path) as conn:
        return bool(conn.execute("SELECT 1 FROM documents WHERE user_id = ? LIMIT 1", (user_id,)).fetchone())


def _duplicate_candidates(conn, user_id):
    # 每份文档返回一行。借助 (doc_id, chunk_index) 索引取首尾和编号出现次数。
    # 沿用原文顺序比较，重复编号和缺失编号均不得通过。
    candidates = conn.execute(
        """SELECT d.id, d.chunk_count,
                  (SELECT c.content FROM doc_chunks c WHERE c.doc_id = d.id AND c.chunk_index = 1),
                  CASE WHEN d.chunk_count > 1 THEN (
                      SELECT c.content FROM doc_chunks c WHERE c.doc_id = d.id AND c.chunk_index = d.chunk_count
                  ) END,
                  (SELECT count(*) FROM doc_chunks c WHERE c.doc_id = d.id AND c.chunk_index IN (1, d.chunk_count)),
                  CASE WHEN d.chunk_count <= 2 THEN (
                      SELECT count(*) FROM doc_chunks c WHERE c.doc_id = d.id
                  ) END
           FROM documents d
           WHERE d.user_id = ? AND d.chunk_count IN (
               SELECT chunk_count FROM documents WHERE user_id = ? AND chunk_count > 0
               GROUP BY chunk_count HAVING count(*) > 1
           )
           ORDER BY d.created_at DESC, d.id DESC""",
        (user_id, user_id),
    )
    possible = {}
    skipped = 0
    for key, count, first, last, ends, actual in candidates:
        if first is None or (count > 1 and last is None) or ends != min(count, 2):
            skipped += 1
            continue
        signature = upload_index.content_fingerprint((first,) if count == 1 else (first, last))
        # 一、二段文档已读完全部内容。额外行不应误判为相同，保留占位以沿用旧的跳过统计。
        candidate = key if count > 2 or actual == count else None
        possible.setdefault((count, signature), []).append(candidate)
    return possible, skipped


def duplicate_groups(user_id: str, db_path: Path | None = None, *, details=False) -> dict:
    """显式检查本账号中已有的相同正文。只读操作，跳过不同片段数或不同首尾的候选。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        possible, skipped = _duplicate_candidates(conn, user_id)
        matches = {}
        # 按候选组及文档原顺序回填结果，避免 SQL 分批或按主键读取改变同组显示顺序。
        trials = (
            (key, count, sig) for (count, sig), keys in possible.items()
            if len(keys) > 1 for key in keys
        )
        while batch := list(islice(trials, 200)):
            counts = {key: count for key, count, _ in batch if count > 2}
            verified = _verified_digests(conn, user_id, counts) if counts else {}
            for key, count, signature in batch:
                digest = signature if count <= 2 else verified.get(key)
                if key is None or digest is None:
                    skipped += 1
                else:
                    matches.setdefault(digest, []).append(key)
        groups = [ids for ids in matches.values() if len(ids) > 1]
        result = {"groups": groups, "skipped": skipped}
        if details:
            # 分页客户端可能还没有加载这些资料。仅补齐同一快照中的重复成员，不返回原文。
            ids = [key for group in groups for key in group]
            result["documents"] = [
                doc for i in range(0, len(ids), document_listing.MAX_PAGE)
                for doc in document_listing.read(conn, user_id, document_ids=ids[i:i + document_listing.MAX_PAGE])
            ]
        return result


def _verified_digests(conn, user_id, counts):
    """同一快照中批量复核有相同首尾的长文档。按切片索引顺序读，不读取向量。"""
    slots = ",".join("?" for _ in counts)
    rows = conn.execute(
        f"""SELECT c.chunk_index, c.content, c.doc_id FROM doc_chunks c
            WHERE c.doc_id IN (SELECT id FROM documents WHERE user_id = ? AND id IN ({slots}))
            ORDER BY c.doc_id, c.chunk_index""", (user_id, *counts),
    )
    verified = {}
    for key, parts in groupby(rows, key=lambda r: r[2]):
        try:
            verified[key] = upload_index.content_fingerprint(_in_order(parts, counts[key]))
        except ValueError:
            continue
    return verified


def verified_text(conn, user_id, doc_id, count):
    """旧库可能有不连续或重复的编号。只对连续且完整的原文分组。"""
    rows = conn.execute(
        """SELECT c.chunk_index, c.content FROM doc_chunks c JOIN documents d ON d.id = c.doc_id
           WHERE d.user_id = ? AND d.id = ? ORDER BY c.chunk_index LIMIT ?""",
        (user_id, doc_id, count + 1),
    )
    yield from _in_order(rows, count)


def _in_order(rows, count):
    seen = 0
    for seen, row in enumerate(rows, 1):
        if seen > count or seen != row[0]:
            raise ValueError("原文片段序号异常，已停止操作")
        yield row[1]
    if not seen or seen != count:
        raise ValueError("原文片段数量有变化，请刷新资料")
