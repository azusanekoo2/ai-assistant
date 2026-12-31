"""导出本人筛选后的全部收藏。用户核对范围后才可附加原文或私人备注。"""

import hashlib
import json

import bookmark_store
import pdf_origin
import private_download
from storage import get_conn


def _inspect(conn, user_id, filters):
    """核对所有匹配位置及其版本。只保存每份文档在本次下载中的临时编号。"""
    where, params = bookmark_store.matching(conn, user_id, **filters)
    digest = hashlib.sha256()
    policy = [user_id, filters.get("query", "").strip(), bool(filters.get("only_notes")),
              sorted(set(filters.get("document_ids") or []))]
    digest.update(json.dumps(policy, ensure_ascii=False).encode())
    # 应用中原文片段不可变。收藏内容变更必定增加 revision，移除后再建获得不同的 id。
    rows = conn.execute(
        """SELECT b.id, b.revision, b.doc_id, b.chunk_id, d.filename, c.chunk_index,
                  b.created_at, b.updated_at, b.note <> '' AS has_note """
        + where + bookmark_store.RECENT, params,
    )
    numbers = {}
    total = notes = 0
    for row in rows:
        total += 1
        notes += row["has_note"]
        numbers.setdefault(row["doc_id"], len(numbers) + 1)
        digest.update(json.dumps(tuple(row), ensure_ascii=False).encode())
    info = {"total": total, "document_count": len(numbers), "note_count": notes}
    return info, digest.hexdigest(), numbers, where, params


def preview(user_id, *, db_path=None, **filters):
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        info, plan_id, *_ = _inspect(conn, user_id, filters)
        return {**info, "plan_id": plan_id if info["total"] else None}


def _records(conn, user_id, numbers, where, params, include_content, include_notes):
    # 未勾选的字段不进入结果集。搜索词和「仅看有备注」只参与 WHERE 过滤。
    fields = "b.doc_id, d.filename, c.chunk_index, b.created_at, b.updated_at"
    if include_content:
        fields += ", c.content"
    if include_notes:
        fields += ", b.note"
    rows = conn.execute(f"SELECT {fields} " + where + bookmark_store.RECENT, params)
    while batch := rows.fetchmany(64):
        items = [dict(row) for row in batch]
        pdf_origin.annotate(conn, user_id, items)
        for item in items:
            item["document_number"] = numbers[item.pop("doc_id")]
            yield item


def _json(meta, records):
    yield '{"version": 1, "summary": ' + json.dumps(meta) + ', "bookmarks": [\n'
    for i, item in enumerate(records):
        if i:
            yield ",\n"
        yield json.dumps(item, ensure_ascii=False)
    yield "\n]}\n"


def _txt(meta, records):
    yield f"我的收藏 · {meta['total']} 条 · {meta['document_count']} 份资料\n"
    for i, item in enumerate(records, 1):
        pages = pdf_origin.page_label(item.get("pdf_pages"))
        suffix = " · " + pages if pages else ""
        # 旧版上传的名字可能含换行，不让它改变文本中的行结构。
        name = " ".join(item["filename"].splitlines())
        yield f"\n[{i}] 资料 {item['document_number']} · {name} · 片段 {item['chunk_index']}{suffix}\n"
        yield f"收藏于 {item['created_at']} · 更新于 {item['updated_at']}\n"
        if "content" in item:
            yield f"原文片段\n{item['content']}\n"
        if item.get("note"):
            yield f"私人备注\n{item['note']}\n"


def prepare(user_id, *, plan_id, format, include_content=False, include_notes=False, db_path=None, **filters):
    """在同一读快照中核对计划与生成文件。网络下发期间不占用数据库连接。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        info, expected, numbers, where, params = _inspect(conn, user_id, filters)
        if not info["total"] or plan_id != expected:
            raise bookmark_store.BookmarkConflict("收藏或资料已变化，请重新核对导出范围")
        # 未选择备注时，文件不含有备注的条数，也不含搜索词、版本号或内部标识。
        meta = {"total": info["total"], "document_count": info["document_count"],
                "include_content": include_content, "include_notes": include_notes}
        rows = _records(conn, user_id, numbers, where, params, include_content, include_notes)
        parts = _txt(meta, rows) if format == "txt" else _json(meta, rows)
        return private_download.prepare("bookmarks", format, parts)
