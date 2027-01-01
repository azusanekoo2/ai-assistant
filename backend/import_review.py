"""按文件只读检查，确认时用原上传管线再次解析并校验。服务端不保留预览副本。"""

from math import ceil
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, UploadFile

import auth
import document_api
import rag
from storage import get_conn
from upload_transport import UploadRoute

router = APIRouter(tags=["导入检查"], route_class=UploadRoute)


def _option(conn, upload):
    result = upload.preview(conn)
    if result["status"] != "new":
        return result
    vector = upload.space is not None
    if vector and not rag.is_embedding_configured():
        return {"status": "unavailable"}
    batches = ceil(upload.total_chunks / rag.EMBED_BATCH_SIZE) if vector else 0
    return {**result, "plan_id": upload.review_id(rag.EMBED_BATCH_SIZE), "batches": batches}


def inspect(user_id, filename, raw, db_path=None):
    """在一次数据库快照中检查两种模式，不取得租约。预览最多展示首、中、末三段。"""
    text, encoding, chunks, origin = rag.parse_file(filename, raw)
    warnings = []
    if "\ufffd" in text:
        warnings.append("含替代字符，可能有文字解码失败。请核对或另存为 UTF-8。")
    if "\x00" in text:
        warnings.append("含空字符，可能是其他编码或二进制文件。建议另存为 UTF-8。")
    n = len(chunks)
    if n < 1:
        raise rag.DocumentError("没有可导入的片段")
    keyword = rag.index_for_file(user_id, filename, raw, chunks, True)
    hybrid = rag.index_for_file(user_id, filename, raw, chunks, False)
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        options = {"keyword": _option(conn, keyword), "hybrid": _option(conn, hybrid)}
    return {
        "format": encoding,
        **({"pdf_page_count": origin.count} if origin else {}),
        "characters": len(text),
        "chunk_count": n,
        "index_characters": sum(len(c) for c in chunks),
        "group": keyword.review_group(),
        "options": options,
        "model": rag.get_embedding_config()[2],
        "warnings": warnings,
        "samples": [
            {"chunk_index": i + 1, "content": chunks[i], **({"pdf_pages": origin.locations[i]} if origin else {})}
            for i in sorted({0, (n - 1) // 2, n - 1})
        ],
    }


@router.post("/api/documents/import/inspect", summary="只读核对文件解码、片段、重复状态和预计批次")
def inspect_file(file: UploadFile = File(...), current_user: dict = Depends(auth.get_current_user)):
    # 同步端点在线程池运行，解析 PDF 不占用异步对话循环。
    try:
        raw = file.file.read(rag.MAX_FILE_SIZE + 1)
        return inspect(current_user["id"], file.filename or "untitled.txt", raw)
    except rag.DocumentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except Exception:
        raise HTTPException(status_code=500, detail="暂时无法检查这个文件，请稍后重试") from None


# 独立路径确保旧服务遇到新请求时不会执行普通上传。
@router.post("/api/documents/import/confirm", summary="按已核对的文件和方式提交导入")
async def confirm_file(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    plan_id: str = Form(pattern="^[0-9a-f]{64}$"),
    mode: Literal["hybrid", "keyword"] = Form(...),
    confirmed: Literal["true"] = Form(...),
    prefer: str = Header(default=""),
    current_user: dict = Depends(auth.get_current_user),
):
    enqueue = background_tasks.add_task if prefer.strip().lower() == "respond-async" else None
    return await document_api.ingest_file(
        file, current_user["id"], keyword_only=mode == "keyword", enqueue=enqueue, review_id=plan_id,
    )
