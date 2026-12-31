"""仅导出本人已保存的对话。按行写入临时文件，数据库读事务在网络发送前结束。"""

import json
from tempfile import SpooledTemporaryFile
from urllib.parse import urlsplit

from starlette.responses import StreamingResponse

import pdf_origin
from session_store import export_snapshot

SPOOL_LIMIT = 2 * 1024 * 1024
CHUNK_SIZE = 64 * 1024
MEDIA = {"txt": "text/plain", "json": "application/json"}
FINISH = {"stopped": "已停止", "failed": "生成失败"}


def _text(value):
    return value if isinstance(value, str) else ""


def _number(value):
    return type(value) is int and value > 0


def _scope(records):
    result = []
    for record in records:
        if not isinstance(record, dict) or not _text(record.get("filename")):
            continue
        entry = {"filename": record["filename"]}
        focus = record.get("focus")
        if isinstance(focus, dict):
            if focus.get("mode") == "chunk" and _number(focus.get("chunk_index")):
                entry["chunk_index"] = focus["chunk_index"]
            elif focus.get("mode") == "passages":
                indices = focus.get("chunk_indices")
                if isinstance(indices, list) and indices and all(_number(n) for n in indices):
                    entry["chunk_indices"] = indices
            elif focus.get("mode") == "overview":
                entry["overview"] = True
        result.append(entry)
    return result


def _sources(records):
    """只选取展示字段。网站只保留站点名，忽略链接参数、路径与账号信息。"""
    result = []
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("type") == "web":
            entry = {"type": "web", "title": _text(record.get("title"))}
            try:
                parts = urlsplit(_text(record.get("url")))
                if parts.scheme in ("https", "http") and parts.hostname:
                    entry["site"] = parts.hostname
            except ValueError:
                pass
        elif record.get("type") in (None, "doc"):
            entry = {"type": "doc", "filename": _text(record.get("filename"))}
            if _number(record.get("chunk_index")):
                entry["chunk_index"] = record["chunk_index"]
                if pdf_origin.valid_pages(record.get("pdf_pages")):
                    entry["pdf_pages"] = record["pdf_pages"]
            if record.get("match_mode") == "passages":
                entry["source_number"] = len(result) + 1
            if record.get("sampled") is True:
                entry["sampled"] = True
        else:
            continue
        entry["content"] = _text(record.get("content"))
        result.append(entry)
    return result


def _message(message, include_sources):
    entry = {key: message[key] for key in ("role", "created_at", "content")}
    status = (message["trace"] or {}).get("finish_status")
    if entry["role"] == "assistant" and isinstance(status, str) and status in FINISH:
        entry["finish_status"] = status
    if include_sources:
        if entry["role"] == "user":
            entry["document_scope"] = _scope(message["document_scope"])
        else:
            entry["sources"] = _sources(message["sources"])
    return entry


def _label(item):
    if item.get("type") == "web":
        site = item.get("site")
        return (item["title"] or "网页") + (f" · {site}" if site else "")
    label = item["filename"] or "资料"
    if "source_number" in item:
        label = f"选段 {item['source_number']} · {label}"
    if "chunk_index" in item:
        label += f" · 片段 {item['chunk_index']}"
    if "pdf_pages" in item:
        label += " · " + pdf_origin.page_label(item["pdf_pages"])
    if "chunk_indices" in item:
        label += " · 片段 " + "、".join(str(n) for n in item["chunk_indices"])
    if item.get("overview"):
        label += " · 资料概览"
    if item.get("sampled"):
        label += " · 抽样"
    return label


def _txt(meta, messages):
    yield f"{meta['title']}\n{meta['message_count']} 条消息 · 时间采用 UTC\n"
    for entry in messages:
        name = "我" if entry["role"] == "user" else "助手"
        if entry.get("finish_status"):
            name += f"（{FINISH[entry['finish_status']]}）"
        yield f"\n{name} · {entry['created_at']}\n{entry['content']}\n"
        for doc in entry.get("document_scope", ()):
            yield f"选用资料 · {_label(doc)}\n"
        for i, item in enumerate(entry.get("sources", ()), 1):
            yield f"\n[引用 {i}] {_label(item)}\n{item['content']}\n"


def _json(meta, messages, include_sources):
    yield '{"version": 1, "session": ' + json.dumps(meta, ensure_ascii=False)
    yield ', "include_sources": ' + json.dumps(include_sources) + ', "messages": [\n'
    for i, entry in enumerate(messages):
        if i:
            yield ",\n"
        yield json.dumps(entry, ensure_ascii=False)
    yield "\n]}\n"


class ExportResponse(StreamingResponse):
    """发送失败或客户端断开时也关闭临时文件。"""

    def __init__(self, file, fmt):
        self._file = file
        size = file.tell()
        file.seek(0)
        super().__init__(
            iter(lambda: file.read(CHUNK_SIZE), b""),
            media_type=MEDIA[fmt],
            headers={
                "Content-Disposition": f'attachment; filename="conversation.{fmt}"',
                "Content-Length": str(size),
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            },
        )

    async def __call__(self, scope, receive, send):
        with self._file:
            await super().__call__(scope, receive, send)


def prepare(user_id, session_id, *, revision, fmt, include_sources=False, db_path=None):
    """在工作线程内准备完整快照，导出失败时不发送半份 JSON。"""
    if fmt not in MEDIA:
        raise ValueError("未知导出格式")
    file = SpooledTemporaryFile(max_size=SPOOL_LIMIT, mode="w+b")
    try:
        with export_snapshot(user_id, session_id, revision, include_sources=include_sources, db_path=db_path) as snapshot:
            if snapshot is None:
                file.close()
                return None
            details, rows = snapshot
            meta = {k: details[k] for k in ("title", "created_at", "updated_at", "message_count")}
            messages = (_message(row, include_sources) for row in rows)
            parts = _txt(meta, messages) if fmt == "txt" else _json(meta, messages, include_sources)
            for part in parts:
                file.write(part.encode("utf-8", errors="replace"))
        return ExportResponse(file, fmt)
    except BaseException:
        file.close()
        raise
