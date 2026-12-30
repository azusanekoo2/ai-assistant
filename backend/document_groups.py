"""按账号保存常用资料范围。仅维护已有文档的有序引用，不复制正文、向量或对话。"""

import unicodedata
import uuid

from document_focus import MAX_SELECTED_DOCUMENTS
from document_store import scope_clause
from storage import get_conn, now_iso


NAME_LIMIT = 60


class GroupMissing(LookupError):
    pass


class GroupConflict(ValueError):
    pass


def initialize(conn):
    # 使用与文档表的联合外键，数据库也会拒绝将另一账号的文档编入当前组。
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_owner ON documents(user_id,id)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS document_groups (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            id TEXT NOT NULL,
            name TEXT NOT NULL,
            name_key TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, id),
            UNIQUE (user_id, name_key)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS document_group_members (
            user_id TEXT NOT NULL,
            group_id TEXT NOT NULL,
            doc_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY (user_id, group_id, doc_id),
            UNIQUE (user_id, group_id, position),
            FOREIGN KEY (user_id, group_id) REFERENCES document_groups(user_id,id) ON DELETE CASCADE,
            FOREIGN KEY (user_id, doc_id) REFERENCES documents(user_id,id) ON DELETE CASCADE
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_groups_doc ON document_group_members(user_id,doc_id)
    """)


def _read(conn, user_id, group_id=None):
    # 单条语句获取当前文件名。删除成员后仍保留空组，绝不将它视为全库选择。
    params = (user_id,) if group_id is None else (user_id, group_id)
    condition = "" if group_id is None else " AND g.id = ?"
    rows = conn.execute(
        """SELECT g.id, g.name, g.revision, g.updated_at, d.id AS doc_id, d.filename
           FROM document_groups g
           LEFT JOIN document_group_members m ON m.user_id=g.user_id AND m.group_id=g.id
           LEFT JOIN documents d ON d.user_id=m.user_id AND d.id=m.doc_id
           WHERE g.user_id = ?""" + condition + " ORDER BY g.updated_at DESC, g.id DESC, m.position",
        params,
    )
    groups = {}
    for row in rows:
        group = groups.setdefault(row["id"], {
            "id": row["id"], "name": row["name"], "revision": row["revision"],
            "updated_at": row["updated_at"], "documents": [],
        })
        if row["doc_id"] is not None:
            group["documents"].append({"id": row["doc_id"], "filename": row["filename"]})
    return list(groups.values())


def list_groups(user_id, db_path=None):
    with get_conn(db_path) as conn:
        return _read(conn, user_id)


def _current(conn, user_id, group_id, expected):
    groups = _read(conn, user_id, group_id)
    if not groups:
        raise GroupMissing("资料组不存在或已删除")
    group = groups[0]
    if expected is not None and group["revision"] != expected:
        raise GroupConflict("资料组已变化，请刷新后核对")
    return group


def get_group(user_id, group_id, expected=None, db_path=None):
    with get_conn(db_path) as conn:
        return _current(conn, user_id, group_id, expected)


def _check_name(conn, user_id, name, group_id):
    name = unicodedata.normalize("NFC", name.strip())
    if not name or len(name) > NAME_LIMIT or not name.isprintable():
        raise ValueError(f"请填写 1 至 {NAME_LIMIT} 字的资料组名称，不含控制字符")
    key = name.casefold()
    if conn.execute(
        "SELECT 1 FROM document_groups WHERE user_id = ? AND name_key = ? AND id != ?",
        (user_id, key, group_id),
    ).fetchone():
        raise GroupConflict("已有同名资料组，请换一个名称")
    return name, key


def _replace_members(conn, user_id, group_id, ids):
    if not ids or len(ids) > MAX_SELECTED_DOCUMENTS or len(set(ids)) != len(ids):
        raise ValueError(f"请选择 1 至 {MAX_SELECTED_DOCUMENTS} 份不同的资料")
    found = conn.execute(
        "SELECT COUNT(*) FROM documents d WHERE d.user_id = ?" + scope_clause(ids), (user_id, *ids),
    ).fetchone()[0]
    if found != len(ids):
        raise GroupMissing("所选资料不可用，请重新选择")
    conn.execute("DELETE FROM document_group_members WHERE user_id = ? AND group_id = ?", (user_id, group_id))
    conn.executemany(
        "INSERT INTO document_group_members (user_id,group_id,doc_id,position) VALUES (?,?,?,?)",
        ((user_id, group_id, doc_id, i) for i, doc_id in enumerate(ids)),
    )


def create_group(user_id, name, ids, db_path=None):
    group_id = uuid.uuid4().hex
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        name, key = _check_name(conn, user_id, name, group_id)
        conn.execute(
            "INSERT INTO document_groups(user_id,id,name,name_key,updated_at) VALUES(?,?,?,?,?)",
            (user_id, group_id, name, key, now_iso()),
        )
        _replace_members(conn, user_id, group_id, ids)
        return _current(conn, user_id, group_id, None)


def update_group(user_id, group_id, expected, *, name=None, ids=None, db_path=None):
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        old = _current(conn, user_id, group_id, expected)
        if name is None and ids is None:
            raise ValueError("请选择要更新的内容")
        name, key = _check_name(conn, user_id, old["name"] if name is None else name, group_id)
        if ids is not None:
            _replace_members(conn, user_id, group_id, ids)
        conn.execute(
            """UPDATE document_groups SET name=?, name_key=?, revision=revision+1, updated_at=?
               WHERE user_id = ? AND id = ?""", (name, key, now_iso(), user_id, group_id),
        )
        return _current(conn, user_id, group_id, None)


def delete_group(user_id, group_id, expected, db_path=None):
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _current(conn, user_id, group_id, expected)
        conn.execute("DELETE FROM document_groups WHERE user_id = ? AND id = ?", (user_id, group_id))
