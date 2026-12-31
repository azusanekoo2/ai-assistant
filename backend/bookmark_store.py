"""本人原文收藏与私人备注。只引用原文的行 ID，不复制正文，不参与索引和模型输入。"""

import unicodedata
import uuid

import pdf_origin
from storage import get_conn, now_iso, scope_clause

NOTE_LIMIT = 2000


class BookmarkMissing(LookupError):
    def __init__(self):
        super().__init__("收藏或原文片段已删除或不可用")


class BookmarkConflict(ValueError):
    pass


def initialize(conn):
    # documents(user_id,id) 由资料组迁移创建。原文行 ID 在同一文件内关联，防止挂到其他账号的切片。
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_chunks_doc_row ON doc_chunks(doc_id,id)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS document_bookmarks (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            id TEXT NOT NULL,
            doc_id TEXT NOT NULL,
            chunk_id INTEGER NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            revision INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, id),
            UNIQUE (user_id, doc_id, chunk_id),
            FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id,id) ON DELETE CASCADE,
            FOREIGN KEY (doc_id, chunk_id) REFERENCES doc_chunks(doc_id,id) ON DELETE CASCADE
        )
    """)
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_bookmarks_recent
                    ON document_bookmarks(user_id, updated_at DESC, id DESC)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_bookmarks_chunk ON document_bookmarks(doc_id, chunk_id)")


def _clean(note):
    note = note.replace("\r\n", "\n").replace("\r", "\n")
    if len(note) > NOTE_LIMIT or any(
            ch not in "\n\t" and unicodedata.category(ch) in ("Cc", "Cs") for ch in note):
        raise ValueError(f"备注不能含控制字符，最多 {NOTE_LIMIT} 字")
    return note.strip()


def summary(conn, user_id, doc_id):
    """返回删除前提示所需的数量与版本，不返回备注正文。"""
    row = conn.execute(
        """SELECT d.bookmark_revision, COUNT(b.id) AS bookmark_count,
                  SUM(CASE WHEN b.note != '' THEN 1 ELSE 0 END) AS note_count
           FROM documents d LEFT JOIN document_bookmarks b ON b.doc_id=d.id AND b.user_id=d.user_id
           WHERE d.user_id = ? AND d.id = ? GROUP BY d.id""",
        (user_id, doc_id),
    ).fetchone()
    if not row:
        return None
    return dict(row) if row["bookmark_count"] else {}


def markers(conn, user_id, doc_id, indices):
    """阅读器只需要本页标记。真正的备注在用户显式打开编辑器或收藏列表时查询。"""
    if not indices:
        return []
    marks = ",".join("?" for _ in indices)
    rows = conn.execute(
        f"""SELECT c.chunk_index, b.note <> '' AS has_note
            FROM doc_chunks c JOIN document_bookmarks b ON b.chunk_id=c.id AND c.doc_id=b.doc_id
            WHERE b.user_id = ? AND b.doc_id = ? AND c.chunk_index IN ({marks}) ORDER BY c.chunk_index""",
        (user_id, doc_id, *indices),
    )
    return [{"chunk_index": r["chunk_index"], "has_note": bool(r["has_note"])} for r in rows]


def _locate(conn, user_id, doc_id, index):
    rows = conn.execute(
        """SELECT d.id AS doc_id, d.filename, c.id AS chunk_id, c.chunk_index, c.content,
                  b.id, b.note, b.revision, b.created_at, b.updated_at
           FROM documents d JOIN doc_chunks c ON c.doc_id=d.id
           LEFT JOIN document_bookmarks b ON b.doc_id=d.id AND b.chunk_id=c.id AND b.user_id=d.user_id
           WHERE d.user_id = ? AND d.id = ? AND c.chunk_index = ? LIMIT 2""",
        (user_id, doc_id, index),
    ).fetchall()
    if not rows:
        raise BookmarkMissing
    if len(rows) != 1:
        raise BookmarkConflict("原文片段编号重复，请先核对资料")
    item = dict(rows[0])
    key = item.pop("chunk_id")
    pdf_origin.annotate(conn, user_id, [item])
    return key, item


def locate(user_id, doc_id, index, db_path=None):
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        return _locate(conn, user_id, doc_id, index)[1]


_JOIN = """FROM document_bookmarks b JOIN documents d ON b.user_id=d.user_id AND b.doc_id=d.id
           JOIN doc_chunks c ON c.doc_id=b.doc_id AND c.id=b.chunk_id WHERE b.user_id = ?"""
_SELECT = """SELECT b.id, b.doc_id, d.filename, c.chunk_index, c.content, b.note, b.revision,
                    b.created_at, b.updated_at """


RECENT = " ORDER BY b.updated_at DESC, b.id DESC"


def matching(conn, user_id, *, query="", document_ids=None, only_notes=False):
    """收藏列表与导出共用同一套归属、选定范围和字面匹配规则。"""
    ids = list(dict.fromkeys(document_ids)) if document_ids is not None else None
    condition = scope_clause(ids)
    params = (user_id, *(ids or []))
    if ids is not None:
        count = conn.execute("SELECT COUNT(*) FROM documents d WHERE d.user_id = ?" + condition, params).fetchone()[0]
        if not ids or count != len(ids):
            raise BookmarkMissing
    where = _JOIN + condition
    if only_notes:
        where += " AND b.note <> ''"
    term = query.strip()
    if term:
        where += """ AND (instr(lower(b.note), lower(?)) > 0 OR instr(lower(d.filename), lower(?)) > 0
                    OR instr(lower(c.content), lower(?)) > 0)"""
        params += (term, term, term)
    return where, params


def search(user_id, *, query="", document_ids=None, only_notes=False, offset=0, limit=12, db_path=None):
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        where, params = matching(conn, user_id, query=query, document_ids=document_ids, only_notes=only_notes)
        total = conn.execute("SELECT COUNT(*) " + where, params).fetchone()[0]
        rows = conn.execute(
            _SELECT + where + RECENT + " LIMIT ? OFFSET ?", (*params, limit, offset),
        )
        items = [dict(row) for row in rows]
        pdf_origin.annotate(conn, user_id, items)
        return {"bookmarks": items, "total": total, "offset": offset, "has_more": offset + len(items) < total}


def _advance(conn, user_id, doc_id):
    conn.execute(
        "UPDATE documents SET bookmark_revision=bookmark_revision+1 WHERE user_id = ? AND id = ?",
        (user_id, doc_id),
    )


def create(user_id, doc_id, index, note="", db_path=None):
    note = _clean(note)
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        key, current = _locate(conn, user_id, doc_id, index)
        if current["id"]:
            raise BookmarkConflict("片段已收藏，请查看最新备注")
        uid = uuid.uuid4().hex
        now = now_iso()
        conn.execute(
            """INSERT INTO document_bookmarks (user_id,id,doc_id,chunk_id,note,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?)""", (user_id, uid, doc_id, key, note, now, now),
        )
        _advance(conn, user_id, doc_id)
        return {**current, "id": uid, "note": note, "revision": 1, "created_at": now, "updated_at": now}


def _current(conn, user_id, uid, revision):
    row = conn.execute(_SELECT + _JOIN + " AND b.id = ?", (user_id, uid)).fetchone()
    if not row:
        raise BookmarkMissing
    if row["revision"] != revision:
        raise BookmarkConflict("这条收藏已更新，请核对最新备注")
    item = dict(row)
    pdf_origin.annotate(conn, user_id, [item])
    return item


def update(user_id, uid, revision, note, db_path=None):
    note = _clean(note)
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = _current(conn, user_id, uid, revision)
        if note == current["note"]:
            return current
        now = now_iso()
        conn.execute(
            """UPDATE document_bookmarks SET note=?, revision=revision+1, updated_at=?
               WHERE user_id = ? AND id = ? AND revision = ?""", (note, now, user_id, uid, revision),
        )
        _advance(conn, user_id, current["doc_id"])
        return {**current, "note": note, "revision": revision + 1, "updated_at": now}


def delete(user_id, uid, revision, db_path=None):
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        item = _current(conn, user_id, uid, revision)
        conn.execute("DELETE FROM document_bookmarks WHERE user_id = ? AND id = ? AND revision = ?",
                     (user_id, uid, revision))
        _advance(conn, user_id, item["doc_id"])
        return {"deleted": True, "id": uid}
