"""始终在用户会话的范围内读写历史、引用、Trace 和用量。"""

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import uuid

import bookmark_store
from storage import get_conn, now_iso as _now_iso

# ==================== 会话与消息 CRUD（按 user_id 严格隔离） ====================


TITLE_LIMIT = 80


class SessionChanged(Exception):
    def __init__(self):
        super().__init__("对话已更新，请刷新后再确认")


def _session(row):
    return {**dict(row), "pinned": bool(row["pinned"])} if row else None


def create_session(
    user_id: str,
    title: str = "新对话",
    db_path: Path | None = None,
) -> dict:
    """为指定用户新建一条会话记录并返回。"""
    session_id = uuid.uuid4().hex[:12]
    now = _now_iso()
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO sessions (id, user_id, title, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (session_id, user_id, title, now, now),
        )
    return {
        "id": session_id,
        "user_id": user_id,
        "title": title,
        "pinned": False,
        "revision": 1,
        "created_at": now,
        "updated_at": now,
    }


def list_sessions(
    user_id: str,
    db_path: Path | None = None,
) -> list[dict]:
    """查询指定用户的全部历史会话，按最近活跃时间倒序排列。"""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, user_id, title, pinned, revision, created_at, updated_at
            FROM sessions
            WHERE user_id = ?
            ORDER BY updated_at DESC, id DESC
            """,
            (user_id,),
        ).fetchall()
    return [_session(row) for row in rows]


def search_sessions(
    user_id: str,
    keyword: str,
    db_path: Path | None = None,
) -> list[dict]:
    """按关键词搜索指定用户的历史会话（同时匹配会话标题与消息正文，严格隔离 user_id）。"""
    cleaned = keyword.strip()
    if not cleaned:
        return list_sessions(user_id=user_id, db_path=db_path)

    # 从每个会话的末尾反向定位最新的字面命中。只返回有界摘要，历史正文按需读取。
    with get_conn(db_path) as conn:
        rows = conn.execute(
            """SELECT s.id, s.user_id, s.title, s.pinned, s.revision, s.created_at, s.updated_at,
                      m.id AS match_id,
                      substr(m.content, max(1, instr(lower(m.content), lower(?)) - 24), 96) AS excerpt
               FROM sessions s LEFT JOIN messages m ON m.session_id=s.id AND m.id=(
                   SELECT recent.id FROM messages recent WHERE recent.session_id=s.id
                   AND instr(lower(recent.content), lower(?)) > 0 ORDER BY recent.id DESC LIMIT 1
               )
               WHERE s.user_id = ? AND (instr(lower(s.title), lower(?)) > 0 OR m.id IS NOT NULL)
               ORDER BY s.updated_at DESC, s.id DESC""",
            (cleaned, cleaned, user_id, cleaned),
        )
        return [_session(row) for row in rows]


def get_session(session_id: str, user_id: str, db_path: Path | None = None) -> dict | None:
    """读取指定用户的单条会话。"""
    with get_conn(db_path) as conn:
        row = conn.execute(
            """SELECT id, user_id, title, pinned, revision, created_at, updated_at
               FROM sessions WHERE id = ? AND user_id = ?""",
            (session_id, user_id),
        ).fetchone()
    return _session(row)


def _details(conn, user_id, session_id):
    row = conn.execute(
        """SELECT s.id, s.title, s.pinned, s.revision, s.created_at, s.updated_at,
                  (SELECT COUNT(*) FROM messages m WHERE m.session_id=s.id) AS message_count
           FROM sessions s WHERE s.user_id = ? AND s.id = ?""",
        (user_id, session_id),
    ).fetchone()
    return _session(row)


def details(user_id, session_id, db_path=None):
    """只取会话元数据与消息数量，不读取正文。"""
    with get_conn(db_path) as conn:
        return _details(conn, user_id, session_id)


def _check_revision(conn, user_id, session_id, expected):
    row = conn.execute(
        "SELECT revision FROM sessions WHERE user_id = ? AND id = ?", (user_id, session_id),
    ).fetchone()
    if row and row["revision"] != expected:
        raise SessionChanged
    return row is not None


def update_session(user_id, session_id, expected, *, title=None, pinned=None, db_path=None):
    """元数据编辑不改变最近一次消息时间。检查版本与写入在同一事务内完成。"""
    if title is None and pinned is None:
        raise ValueError("请指定标题或置顶状态")
    if title is not None:
        title = title.strip()
        if not title or len(title) > TITLE_LIMIT or not title.isprintable():
            raise ValueError(f"请输入 1 至 {TITLE_LIMIT} 字的标题，不含控制字符")
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not _check_revision(conn, user_id, session_id, expected):
            return None
        conn.execute(
            """UPDATE sessions SET title=COALESCE(?, title), pinned=COALESCE(?, pinned), revision=revision+1
               WHERE user_id = ? AND id = ?""",
            (title, pinned, user_id, session_id),
        )
        return _details(conn, user_id, session_id)


def delete_session(
    session_id: str,
    user_id: str,
    db_path: Path | None = None,
    *,
    expected: int | None = None,
) -> bool:
    """先核对版本再删除。原版调用可不传版本，旧库即使缺少级联外键也会清理消息。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if expected is not None and not _check_revision(conn, user_id, session_id, expected):
            return False
        conn.execute(
            "DELETE FROM messages WHERE session_id IN (SELECT id FROM sessions WHERE id = ? AND user_id = ?)",
            (session_id, user_id),
        )
        cursor = conn.execute(
            "DELETE FROM sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        )
        return cursor.rowcount > 0


def add_message(
    session_id: str,
    role: str,
    content: str,
    sources: list[dict] | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    trace: dict | None = None,
    db_path: Path | None = None,
    *,
    user_id: str,
    document_scope: list[dict] | None = None,
) -> dict | None:
    """写入一条消息并更新会话活跃时间（首条用户消息自动生成会话标题）。"""
    now = _now_iso()
    sources_json = json.dumps(sources, ensure_ascii=False) if sources else None
    trace_json = json.dumps(trace, ensure_ascii=False) if trace else None
    safe_prompt = max(0, int(prompt_tokens or 0))
    safe_completion = max(0, int(completion_tokens or 0))

    scope_json = json.dumps(document_scope, ensure_ascii=False) if document_scope else None
    with get_conn(db_path) as conn:
        cursor = conn.execute(
            """INSERT INTO messages (
                   session_id, role, content, sources_json, trace_json, scope_json,
                   prompt_tokens, completion_tokens, created_at
               )
               SELECT id, ?, ?, ?, ?, ?, ?, ?, ? FROM sessions WHERE id = ? AND user_id = ?""",
            (role, content, sources_json, trace_json, scope_json, safe_prompt, safe_completion,
             now, session_id, user_id),
        )
        # 会话可能在模型流式回复期间被删除，不向孤立或不属于本人的会话写入。
        if not cursor.rowcount:
            return None
        message_id = cursor.lastrowid
        title = None
        if role == "user":
            earlier = conn.execute(
                """SELECT 1 FROM messages m JOIN sessions s ON s.id = m.session_id
                   WHERE s.user_id = ? AND s.id = ? AND m.role = 'user' AND m.id < ? LIMIT 1""",
                (user_id, session_id, message_id),
            ).fetchone()
            if not earlier:
                clean = " ".join(content.strip().split())
                title = (clean[:20] + ("..." if len(clean) > 20 else "")) or "新对话"
        conn.execute(
            """UPDATE sessions SET title = CASE WHEN title='新对话' THEN COALESCE(?, title) ELSE title END,
                      updated_at = ?, revision = revision + 1 WHERE id = ? AND user_id = ?""",
            (title, now, session_id, user_id),
        )

    return {
        "id": message_id,
        "session_id": session_id,
        "role": role,
        "content": content,
        "sources": sources or [],
        "document_scope": document_scope or [],
        "trace": trace,
        "prompt_tokens": safe_prompt,
        "completion_tokens": safe_completion,
        "created_at": now,
    }


def _field(row, field, kind, default):
    """兼容旧库缺失、损坏或类型异常的可选 JSON 字段。"""
    if field in row.keys() and row[field]:
        try:
            value = json.loads(row[field])
            if isinstance(value, kind):
                return value
        except (ValueError, TypeError, RecursionError):
            pass
    return default


def _message_fields(row):
    return {
        "role": row["role"],
        "content": row["content"],
        "created_at": row["created_at"],
        "sources": _field(row, "sources_json", list, []),
        "document_scope": _field(row, "scope_json", list, []),
        "trace": _field(row, "trace_json", dict, None),
    }


def _row_to_message(row: sqlite3.Row) -> dict:
    return {
        **_message_fields(row),
        "id": row["id"],
        "session_id": row["session_id"],
        "prompt_tokens": int(row["prompt_tokens"] or 0),
        "completion_tokens": int(row["completion_tokens"] or 0),
    }


@contextmanager
def export_snapshot(user_id, session_id, revision, *, include_sources=False, db_path=None):
    """同一快照内校验归属和版本、读取元数据及全部消息。默认不查资料范围和引用文本。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        info = _details(conn, user_id, session_id)
        if info is None:
            yield None
            return
        if revision is not None and revision != info["revision"]:
            raise SessionChanged
        extra = ", m.sources_json, m.scope_json" if include_sources else ""
        rows = conn.execute(
            f"""SELECT m.role, m.content, m.created_at, m.trace_json{extra}
                FROM messages m JOIN sessions s ON s.id = m.session_id
                WHERE s.user_id = ? AND s.id = ? ORDER BY m.id""",
            (user_id, session_id),
        )
        yield info, (_message_fields(row) for row in rows)


def _history(conn, user_id, session_id, *, limit, before_id=None, after_id=None):
    sql = """SELECT m.* FROM messages m JOIN sessions s ON s.id = m.session_id
             WHERE s.user_id = ? AND s.id = ?"""
    params = [user_id, session_id]
    if before_id is not None:
        sql += " AND m.id < ?"
        params.append(before_id)
    if after_id is not None:
        rows = conn.execute(sql + " AND m.id > ? ORDER BY m.id LIMIT ?", (*params, after_id, limit))
        return [_row_to_message(row) for row in rows]
    if limit is None:
        rows = conn.execute(sql + " ORDER BY m.id", params)
        return [_row_to_message(row) for row in rows]
    rows = conn.execute(sql + " ORDER BY m.id DESC LIMIT ?", (*params, limit)).fetchall()
    return [_row_to_message(row) for row in reversed(rows)]


def get_messages(
    session_id: str,
    limit: int | None = None,
    db_path: Path | None = None,
    *,
    user_id: str,
    before_id: int | None = None,
) -> list[dict]:
    """只读取本人会话，按时间正序返回最近 limit 条。"""
    with get_conn(db_path) as conn:
        return _history(conn, user_id, session_id, limit=limit, before_id=before_id)


def _around(conn, user_id, session_id, target, size):
    """新旧两侧分别按消息主键取有限条。靠近会话首尾时用另一侧填满一页。"""
    hit = conn.execute(
        """SELECT m.* FROM messages m JOIN sessions s ON s.id=m.session_id
           WHERE s.user_id=? AND s.id=? AND m.id=?""", (user_id, session_id, target),
    ).fetchone()
    if not hit:
        return None
    past = _history(conn, user_id, session_id, limit=size, before_id=target)
    future = _history(conn, user_id, session_id, limit=size, after_id=target)
    left = min(len(past), max(size // 2, size - 1 - len(future)))
    right = size - 1 - left
    messages = past[len(past) - left:] + [_row_to_message(hit)] + future[:right]
    return {
        "messages": messages, "target_id": target, "has_more": len(past) > left,
        "before_id": messages[0]["id"] if len(past) > left else None,
        "after_id": messages[-1]["id"] if len(future) > right else None,
    }


def message_page(user_id, session_id, *, limit=None, before_id=None, after_id=None, around_id=None, db_path=None):
    """一次快照读取会话与消息。向前翻页用最早消息 ID，避免新增消息引起偏移重复。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        session = conn.execute(
            "SELECT id, user_id, title, pinned, revision, created_at, updated_at FROM sessions WHERE user_id = ? AND id = ?",
            (user_id, session_id),
        ).fetchone()
        if not session:
            return None
        if around_id is not None:
            page = _around(conn, user_id, session_id, around_id, limit or 30)
            return {"session": _session(session), **page} if page else None
        if after_id is not None:
            size = limit or 30
            rows = _history(conn, user_id, session_id, after_id=after_id, limit=size + 1)
            more = len(rows) > size
            return {"session": _session(session), "messages": rows[:size], "has_more": more,
                    "after_id": rows[size - 1]["id"] if more else None}
        # 旧客户端不传分页参数时仍返回全部历史。
        page_size = limit if limit is not None else (30 if before_id is not None else None)
        messages = _history(conn, user_id, session_id, before_id=before_id,
                            limit=None if page_size is None else page_size + 1)
        has_more = page_size is not None and len(messages) > page_size
        if has_more:
            messages = messages[1:]
        return {"session": _session(session), "messages": messages, "has_more": has_more,
                "before_id": messages[0]["id"] if has_more else None}


def get_user_usage(
    user_id: str,
    db_path: Path | None = None,
) -> dict:
    """汇总指定用户的累计 Token 消耗（仅统计仍保留的会话记录）。"""
    with get_conn(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COALESCE(SUM(m.prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(m.completion_tokens), 0) AS completion_tokens
            FROM messages AS m
            JOIN sessions AS s ON m.session_id = s.id
            WHERE s.user_id = ?
            """,
            (user_id,),
        ).fetchone()
    prompt_tokens = int(row["prompt_tokens"] or 0)
    completion_tokens = int(row["completion_tokens"] or 0)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }


def document_references(user_id, doc_id, *, limit=5, offset=0, db_path=None):
    """统计明确指向文档的提问和回答，同一条回答的多个片段只计一次。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        bookmarks = bookmark_store.summary(conn, user_id, doc_id)
        if bookmarks is None:
            return None
        memberships = conn.execute(
            "SELECT COUNT(*) FROM document_group_members WHERE user_id = ? AND doc_id = ?",
            (user_id, doc_id),
        ).fetchone()[0]
        # 文档 ID 为十六进制，先跳过不含 ID 的旧消息，再逐项核对结构化引用。
        # 仅包含文件名或内容中的同一段字符不会被计入，损坏的 JSON 也不影响其余结果。
        rows = conn.execute(
            """SELECT s.id, s.title, m.id AS message_id, m.created_at, m.role,
                      CASE WHEN m.role='user' THEN m.scope_json ELSE m.sources_json END AS refs
               FROM sessions s JOIN messages m ON m.session_id=s.id
               WHERE s.user_id=? AND (
                   (m.role='user' AND instr(m.scope_json, ?) > 0)
                   OR (m.role='assistant' AND instr(m.sources_json, ?) > 0)
               )""", (user_id, doc_id, doc_id),
        )
        sessions = {}
        for row in rows:
            try:
                refs = json.loads(row["refs"])
            except (ValueError, TypeError, RecursionError):
                continue
            question = row["role"] == "user"
            key = "id" if question else "doc_id"
            if not isinstance(refs, list) or not any(
                isinstance(r, dict) and r.get(key) == doc_id and r.get("type") != "web" for r in refs
            ):
                continue
            entry = sessions.setdefault(row["id"], {
                "id": row["id"], "title": row["title"], "questions": 0, "answers": 0,
                "last_message_id": 0,
            })
            entry["questions" if question else "answers"] += 1
            if row["message_id"] > entry["last_message_id"]:
                entry.update(last_message_id=row["message_id"], last_used_at=row["created_at"])
    ordered = sorted(sessions.values(), key=lambda entry: -entry["last_message_id"])
    return {
        **bookmarks,
        **({"group_count": memberships} if memberships else {}),
        "sessions": ordered[offset:offset + limit],
        "total": len(ordered), "has_more": offset + limit < len(ordered),
        "questions": sum(s["questions"] for s in ordered),
        "answers": sum(s["answers"] for s in ordered),
    }
