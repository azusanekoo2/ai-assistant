"""按账号筛选会话。侧栏按置顶优先的稳定游标分批，旧接口保留活动时间顺序。"""

from storage import get_conn

PAGE_SIZE = 40
MAX_PAGE = 100


def session_record(row):
    return {**dict(row), "pinned": bool(row["pinned"])} if row else None


def _read(conn, user_id, *, query="", pinned_first=False, limit=None, cursor=None):
    select = "SELECT s.id, s.user_id, s.title, s.pinned, s.revision, s.created_at, s.updated_at"
    tables = " FROM sessions s"
    where = " WHERE s.user_id = ?"
    params = [user_id]
    if query:
        # 命中原消息时只返回定位编号和摘要。标题单独命中时仍然保留会话。
        select += """, m.id AS match_id,
                     substr(m.content, max(1, instr(lower(m.content), lower(?)) - 24), 96) AS excerpt"""
        tables += """ LEFT JOIN messages m ON m.session_id=s.id AND m.id=(
                         SELECT recent.id FROM messages recent WHERE recent.session_id=s.id
                         AND instr(lower(recent.content), lower(?)) > 0 ORDER BY recent.id DESC LIMIT 1
                     )"""
        where += " AND (instr(lower(s.title), lower(?)) > 0 OR m.id IS NOT NULL)"
        params = [query, query, user_id, query]
    if cursor:
        where += " AND (s.pinned, s.updated_at, s.id) < (?, ?, ?)"
        params += [int(cursor["pinned"]), cursor["updated_at"], cursor["id"]]
    order = " ORDER BY " + ("s.pinned DESC, " if pinned_first else "") + "s.updated_at DESC, s.id DESC"
    if limit is not None:
        order += " LIMIT ?"
        params.append(limit)
    rows = conn.execute(select + tables + where + order, params)
    return [session_record(row) for row in rows]


def list_sessions(user_id, db_path=None):
    with get_conn(db_path) as conn:
        return _read(conn, user_id)


def search_sessions(user_id, keyword, db_path=None):
    with get_conn(db_path) as conn:
        return _read(conn, user_id, query=keyword.strip())


def page(user_id, *, query="", cursor=None, limit=PAGE_SIZE, db_path=None):
    """一次快照中取得置顶优先的一页。仅普通首页另查最近活动的一条，不让置顶改变登录落点。"""
    if not 1 <= limit <= MAX_PAGE:
        raise ValueError("会话页大小无效")
    query = query.strip()
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        items = _read(conn, user_id, query=query, pinned_first=True, cursor=cursor, limit=limit + 1)
        next_cursor = None
        if len(items) > limit:
            items.pop()
            next_cursor = {key: items[-1][key] for key in ("pinned", "updated_at", "id")}
        result = {"sessions": items, "next_cursor": next_cursor}
        if not query and cursor is None:
            recent = _read(conn, user_id, limit=1)
            result["latest"] = recent[0] if recent else None
        return result
