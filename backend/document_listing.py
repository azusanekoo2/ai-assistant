"""按资料归属和稳定游标查询最近上传、文件类型、索引、收藏及字面搜索。"""

from storage import get_conn, scope_clause
import pdf_origin
import upload_index

PAGE_SIZE = 40
MAX_PAGE = 100
TOOL_PAGE = 20
TOOL_NAME_LIMIT = 180
MAX_OFFSET = 2**31 - 1
_FILENAME_MATCH = "instr(lower(d.filename), lower(?)) > 0"
_ORDER = " ORDER BY d.created_at DESC, d.id DESC"


def _scope(user_id, document_ids):
    return " WHERE d.user_id = ?" + scope_clause(document_ids), [user_id, *(document_ids or ())]


def tool_page(user_id, *, document_ids=None, query="", limit=TOOL_PAGE, offset=0, db_path=None):
    """给对话工具的精简目录。只查文件名与片段数，ID 不进入工具结果。"""
    if (not isinstance(query, str) or len(query) > 120 or (query and not query.strip())
            or type(limit) is not int or not 1 <= limit <= TOOL_PAGE
            or type(offset) is not int or not 0 <= offset <= MAX_OFFSET):
        raise ValueError("目录参数无效")
    where, params = _scope(user_id, document_ids)
    if query:
        where += " AND " + _FILENAME_MATCH
        params.append(query.strip())
    # 旧记录和上传文件名可能较长，先在 SQLite 中限制读取，再显式标记省略。
    fields = "substr(d.filename, 1, ?), d.chunk_count"
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        total = conn.execute("SELECT count(*) FROM documents d" + where, params).fetchone()[0]
        rows = conn.execute(
            "SELECT " + fields + " FROM documents d" + where + _ORDER + " LIMIT ? OFFSET ?",
            (TOOL_NAME_LIMIT + 1, *params, limit, offset),
        )
        docs = []
        for filename, chunks in rows:
            item = {"filename": filename[:TOOL_NAME_LIMIT], "chunk_count": chunks}
            if len(filename) > TOOL_NAME_LIMIT:
                item["filename_truncated"] = True
            docs.append(item)
    end = offset + len(docs)
    return {"total": total, "offset": offset, "next_offset": end if end < total else None, "documents": docs}


def _document(row, term):
    doc = dict(row)
    content = doc.pop("content", None)
    position = doc.pop("position", None)
    if content and position:
        start = max(0, position - 41)
        end = min(len(content), position + len(term) + 62)
        doc["excerpt"] = ("…" if start else "") + content[start:end] + ("…" if end < len(content) else "")
    return doc


def read(conn, user_id, *, document_ids=None, limit=None, offset=0, cursor=None, query="",
         search_in="all", file_type=None, index_mode=None, saved=None):
    """无查询词时不访问切片。文件名搜索跳过正文；正文搜索取第一处命中。"""
    term = query.strip()
    fields = "d.id, d.filename, d.file_size, d.chunk_count, d.embedding_model, d.index_mode, d.created_at"
    join = ""
    where, params = _scope(user_id, document_ids)
    if cursor:
        where += " AND (d.created_at, d.id) < (?, ?)"
        params.extend([cursor["created_at"], cursor["id"]])
    if file_type:
        where += " AND lower(substr(d.filename, ?)) = ?"
        params.extend([-len(file_type) - 1, "." + file_type])
    if index_mode:
        where += " AND d.index_mode = ?"
        params.append(index_mode)
    if saved:
        where += """ AND EXISTS (SELECT 1 FROM document_bookmarks b
                                WHERE b.user_id = d.user_id AND b.doc_id = d.id"""
        if saved == "notes":
            where += " AND b.note <> ''"
        where += ")"
    if not term:
        fields += ", d.user_id"
    else:
        predicates = []
        if search_in != "content":
            predicates.append(_FILENAME_MATCH)
            params.append(term)
        if search_in != "filename":
            fields += ", m.chunk_index, m.content, instr(lower(m.content), lower(?)) AS position"
            join = """ LEFT JOIN doc_chunks m ON m.doc_id = d.id AND m.id = (
                       SELECT c.id FROM doc_chunks c
                       WHERE c.doc_id = d.id AND instr(lower(c.content), lower(?)) > 0
                       ORDER BY c.chunk_index, c.id LIMIT 1)"""
            params = [term, term, *params]
            predicates.append("m.id IS NOT NULL")
        where += " AND (" + " OR ".join(predicates) + ")"
    tail = _ORDER
    if limit is not None:
        tail += " LIMIT ?"
        params.append(limit)
        if offset:
            tail += " OFFSET ?"
            params.append(offset)
    sql = "SELECT " + fields + " FROM documents d" + join + where + tail
    records = [_document(row, term) for row in conn.execute(sql, params)]
    if term and search_in != "filename":
        pdf_origin.annotate(conn, user_id, records)
    return records


def list_documents(user_id, db_path=None, *, document_ids=None):
    with get_conn(db_path) as conn:
        return read(conn, user_id, document_ids=document_ids)


def search_documents(user_id, query, *, limit=PAGE_SIZE, offset=0, db_path=None):
    """兼容旧版按偏移量的查询接口，保留空白搜索返回空结果的行为。"""
    if not query.strip():
        return {"documents": [], "has_more": False}
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        rows = read(conn, user_id, query=query, limit=limit + 1, offset=offset)
    return {"documents": rows[:limit], "has_more": len(rows) > limit}


def _page(conn, user_id, limit, **options):
    if not 1 <= limit <= MAX_PAGE:
        raise ValueError("每页资料数量无效")
    docs = read(conn, user_id, limit=limit + 1, **options)
    following = None
    if len(docs) > limit:
        docs.pop()
        following = {key: docs[-1][key] for key in ("created_at", "id")}
    return {"documents": docs, "next_cursor": following}


def first_page(user_id, limit=PAGE_SIZE, db_path=None):
    """登录或刷新时，在同一快照下读取首批资料、准确总数和待处理任务。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        pending = upload_index.list_pending(conn, user_id)
        if limit is None:
            # 无 limit 时保留原有客户端使用的完整列表及字段。
            result = {"documents": read(conn, user_id)}
        else:
            result = _page(conn, user_id, limit)
            result["total"] = conn.execute("SELECT COUNT(*) FROM documents WHERE user_id = ?", (user_id,)).fetchone()[0]
        return {**result, "pending_uploads": pending}


def page(user_id, *, limit=PAGE_SIZE, db_path=None, **options):
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        return _page(conn, user_id, limit, **options)
