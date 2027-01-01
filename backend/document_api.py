"""个人资料库 HTTP 接口。每条路由只从登录凭证取得 user_id。"""

from typing import Literal

import anyio
from fastapi import APIRouter, BackgroundTasks, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

import auth
import bookmark_store
import db
import document_comparison
import document_focus
from document_focus import DocumentIds, Passages
import document_groups
import library_api
import document_store
import pdf_origin
import rag
import retrieval
import semantic_index
import session_store
import upload_index
from upload_transport import UploadRoute

router = APIRouter(tags=["文档资料"])
router.include_router(library_api.router)


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    document_ids: DocumentIds
    include_equal: StrictBool = False
    offset: int = Field(default=0, strict=True, ge=0, le=10_000_000)
    limit: int = Field(default=6, strict=True, ge=1, le=12)


@router.post("/api/documents/compare", summary="只读对比两份本人资料的有序原文片段")
def compare_documents(req: Comparison, current_user: dict = Depends(auth.get_current_user)):
    if len(req.document_ids) != 2 or len(set(req.document_ids)) != 2:
        raise HTTPException(status_code=400, detail="请选择两份不同的资料")
    try:
        result = document_comparison.compare(
            current_user["id"], *req.document_ids, offset=req.offset, limit=req.limit, include_equal=req.include_equal,
        )
    except ValueError:
        raise HTTPException(status_code=409, detail="资料片段不完整，无法对比。请核对原文。") from None
    if result is None:
        raise HTTPException(status_code=404, detail="所选资料已删除或不可用，请重新选择")
    return result


def selected_ids(ids):
    return list(dict.fromkeys(ids)) if ids is not None else None


def owned_selection(user_id, document_ids):
    """模型请求前核对整个范围。无效选择统一报错，绝不回退为全库检索。"""
    docs = db.list_documents(user_id, document_ids=document_ids)
    if not document_ids or len(docs) != len(document_ids):
        raise HTTPException(status_code=404, detail="所选资料不可用，请重新选择")
    return [{"id": doc["id"], "filename": doc["filename"]} for doc in docs]


def checked_focus(user_id, ids, focus):
    """预览和对话分别以当下的账号和原文为准。失效时不返回部分结果。"""
    if not ids or (isinstance(focus, document_focus.Chunk) and len(ids) != 1):
        raise HTTPException(status_code=400, detail="请选择资料，单段提问只能指定一份资料")
    result = document_focus.read(user_id, ids, focus)
    if result is None:
        raise HTTPException(status_code=404, detail="所选资料或片段不可用，请重新选择")
    return result


class PassagePreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_ids: DocumentIds
    document_focus: Passages


@router.post("/api/documents/passages/preview", summary="核对本人指定的多个片段，不创建对话或调用模型")
def preview_passages(req: PassagePreview, current_user: dict = Depends(auth.get_current_user)):
    scope, sources = checked_focus(current_user["id"], req.document_ids, req.document_focus)
    return {"document_scope": scope, "sources": sources}


class PassageQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=240)
    document_ids: DocumentIds | None = None
    use_semantic: StrictBool = False
    limit: int = Field(default=8, strict=True, ge=1, le=12)


@router.post("/api/documents/retrieve", summary="在本人资料中按相关度查找片段，不生成回答")
async def retrieve_passages(req: PassageQuery, current_user: dict = Depends(auth.get_current_user)):
    user_id = current_user["id"]
    ids = selected_ids(req.document_ids)
    if ids is not None:
        await anyio.to_thread.run_sync(owned_selection, user_id, ids)
    hits, state = await rag.search_passages(
        user_id, req.query, req.limit, document_ids=ids, use_semantic=req.use_semantic,
    )
    terms = retrieval.tokenize(req.query)
    for hit in hits:
        # 不把内部融合分数展示成置信度。保留原文和有实际重合的词，方便核对。
        hit["matched_terms"] = sorted(terms & retrieval.tokenize(hit["content"]), key=req.query.lower().find)[:12]
        if hit.get("match_mode") != "keyword":
            hit["match_mode"] = "hybrid" if hit["matched_terms"] else "semantic"
        for key in ("score", "keyword_score", "vector_score"):
            hit.pop(key, None)
    return JSONResponse({"hits": hits, "semantic": state}, headers={"Cache-Control": "no-store"})


class FileDigest(BaseModel):
    kind: Literal["text", "pdf", "utf16", "utf32", "docx"]
    size: int = Field(ge=1, le=rag.MAX_FILE_SIZE)
    sha256: str = Field(pattern="^[a-f0-9]{64}$")


@router.post("/api/documents/preflight", summary="仅在本人已校验文件中查找相同字节")
def lookup_document(req: FileDigest, current_user: dict = Depends(auth.get_current_user)):
    return _lookup(req, current_user["id"], keyword_only=False)


@router.post("/api/documents/keyword/preflight", summary="仅在本人的关键词资料中核对文件")
def lookup_keyword(req: FileDigest, current_user: dict = Depends(auth.get_current_user)):
    return _lookup(req, current_user["id"], keyword_only=True)


def _lookup(req, user_id, *, keyword_only):
    _, endpoint, model = rag.get_embedding_config()
    key = upload_index.source_key(user_id, endpoint, model, req.kind, req.size, req.sha256, keyword_only=keyword_only)
    with db.get_conn() as conn:
        conn.execute("BEGIN")
        result = upload_index.lookup_source(conn, user_id, key)
        original = key
        if not keyword_only and result["status"] == "missing":
            original = upload_index.source_key(user_id, endpoint, model, req.kind, req.size, req.sha256,
                                               keyword_only=True)
            result = upload_index.lookup_source(conn, user_id, upload_index.upgraded_key(original, endpoint, model))
        if result["status"] == "missing":
            result = upload_index.lookup_alias(conn, user_id, original, endpoint, model, keyword_only=keyword_only)
    return JSONResponse(result, headers=_upload_headers(pending=result["status"] == "pending"))


uploads = APIRouter(route_class=UploadRoute)


@uploads.post("/api/documents", summary="上传文档并执行切块与向量化入库")
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    prefer: str = Header(default=""),
    current_user: dict = Depends(auth.get_current_user),
):
    enqueue = background_tasks.add_task if prefer.strip().lower() == "respond-async" else None
    return await ingest_file(file, current_user["id"], keyword_only=False, enqueue=enqueue)


# 单独使用路径，防止旧服务器忽略新参数后误调付费向量服务。
@uploads.post("/api/documents/keyword", summary="仅保存原文切片和关键词索引，不请求向量服务")
async def import_keyword(
    file: UploadFile = File(...), current_user: dict = Depends(auth.get_current_user),
):
    return await ingest_file(file, current_user["id"], keyword_only=True)


router.include_router(uploads)


async def ingest_file(file, user_id, *, keyword_only, enqueue=None, review_id=None):
    filename = file.filename or "untitled.txt"
    raw_bytes = await file.read(rag.MAX_FILE_SIZE + 1)
    return await _respond(rag.ingest_document(
        user_id=user_id, filename=filename, raw_bytes=raw_bytes,
        enqueue=enqueue, keyword_only=keyword_only, review_id=review_id,
    ))


class UpgradeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool
    replace_existing: StrictBool = False
    plan_id: str = Field(pattern="^[a-f0-9]{64}$")


@router.post("/api/documents/{doc_id}/semantic", summary="确认启用语义检索或替换不兼容的旧索引")
async def enable_semantic(
    doc_id: str, req: UpgradeRequest, background_tasks: BackgroundTasks, prefer: str = Header(default=""),
    current_user: dict = Depends(auth.get_current_user),
):
    if not req.confirmed:
        raise HTTPException(status_code=400, detail="启用语义检索前请确认向量服务调用")
    enqueue = background_tasks.add_task if prefer.strip().lower() == "respond-async" else None
    return await _respond(rag.upgrade_document(
        current_user["id"], doc_id, req.plan_id, enqueue=enqueue, replace_existing=req.replace_existing,
    ))


async def _respond(operation):
    try:
        result = await operation
        if result.get("status") == "pending":
            return JSONResponse(result, status_code=202, headers=_upload_headers(pending=True))
        return result
    except semantic_index.MissingDocument:
        raise HTTPException(status_code=404, detail="文档不存在或已被删除") from None
    except upload_index.IndexConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except rag.UploadBusy as exc:
        payload = {"detail": str(exc)}
        if exc.upload_id:
            payload.update(status="pending", upload_id=exc.upload_id)
        return JSONResponse(payload, status_code=409, headers=_upload_headers(pending=True))
    except rag.InvalidEmbedding as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except (rag.DocumentError, rag.EmbeddingNotConfigured) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except Exception:
        # SDK 原始错误可能带密钥或请求正文。
        raise HTTPException(status_code=502, detail="文档处理失败，请稍后重试") from None


def _upload_headers(*, pending: bool):
    headers = {"Cache-Control": "no-store"}
    if pending:
        headers["Retry-After"] = str(upload_index.RETRY_SECONDS)
    return headers


@router.get("/api/documents/uploads/{upload_id}", summary="查询本账号内的重复上传进度")
def upload_status(upload_id: str, current_user: dict = Depends(auth.get_current_user)):
    with db.get_conn() as conn:
        result = upload_index.get_status(conn, current_user["id"], upload_id)
    if not result:
        raise HTTPException(status_code=404, detail="任务已结束或不存在", headers=_upload_headers(pending=False))
    return JSONResponse(result, headers=_upload_headers(pending=result["status"] == "pending"))


@router.delete("/api/documents/{doc_id}", summary="删除当前用户的知识库文档")
def delete_document(
    doc_id: str,
    current_user: dict = Depends(auth.get_current_user),
    bookmark_revision: int | None = Query(default=None, ge=1),
):
    try:
        deleted = db.delete_document(doc_id=doc_id, user_id=current_user["id"], bookmark_revision=bookmark_revision)
    except bookmark_store.BookmarkConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if not deleted:
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    return {"deleted": True, "id": doc_id}


class LiteralSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=120)


class DocumentSearch(LiteralSearch):
    limit: int = Field(default=40, strict=True, ge=1, le=100)
    offset: int = Field(default=0, strict=True, ge=0, le=10_000_000)


class ChunkSearch(LiteralSearch):
    page: int = Field(default=1, strict=True, ge=1, le=10_000_000)
    size: int = Field(default=6, strict=True, ge=1, le=20)


@router.post("/api/documents/search", summary="在请求正文中提交文件名或原文搜索词")
def search_library(req: DocumentSearch, current_user: dict = Depends(auth.get_current_user)):
    return document_store.search_documents(current_user["id"], req.query, limit=req.limit, offset=req.offset)


@router.get("/api/documents/search", summary="按文件名或原文查找资料")
def search_documents(
    q: str = Query(min_length=1, max_length=120),
    limit: int = Query(default=40, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000_000),
    current_user: dict = Depends(auth.get_current_user),
):
    return document_store.search_documents(current_user["id"], q, limit=limit, offset=offset)


@router.get("/api/documents/{doc_id}/chunks", summary="分页查看或搜索文档中的原文片段")
def read_document(
    doc_id: str,
    page: int = Query(default=1, ge=1, le=10_000_000),
    size: int = Query(default=6, ge=1, le=20),
    q: str = Query(default="", max_length=120),
    current_user: dict = Depends(auth.get_current_user),
):
    return _read_chunks(current_user["id"], doc_id, page, size, q)


@router.post("/api/documents/{doc_id}/chunks", summary="在请求正文中提交当前资料的原文搜索词")
def search_chunks(doc_id: str, req: ChunkSearch, current_user: dict = Depends(auth.get_current_user)):
    return _read_chunks(current_user["id"], doc_id, req.page, req.size, req.query)


def _read_chunks(user_id, doc_id, page, size, query):
    _, endpoint, model = rag.get_embedding_config()
    result = document_store.read_chunks(
        user_id, doc_id, endpoint=endpoint, model=model, page=page, size=size, query=query,
    )
    if not result:
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    doc = result["document"]
    if not doc["index_compatible"] and rag.is_embedding_configured():
        replace = doc["index_mode"] == "hybrid"
        result["semantic_rebuild" if replace else "semantic_upgrade"] = semantic_index.plan(
            user_id, doc, endpoint, model, rag.EMBED_BATCH_SIZE, replace_existing=replace,
        )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/api/documents/{doc_id}/pdf-pages/{page}", summary="按 PDF 物理页号定位本人的原文片段")
def locate_pdf_page(doc_id: str, page: int, current_user: dict = Depends(auth.get_current_user)):
    try:
        result = pdf_origin.locate(current_user["id"], doc_id, page)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if result is None:
        raise HTTPException(status_code=404, detail="文档不存在或没有对应页码信息")
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/api/documents/{doc_id}/references", summary="按文档 ID 查询曾经选中或引用它的本人会话")
def document_references(
    doc_id: str,
    limit: int = Query(default=5, ge=1, le=30),
    offset: int = Query(default=0, ge=0, le=10_000_000),
    current_user: dict = Depends(auth.get_current_user),
):
    result = session_store.document_references(current_user["id"], doc_id, limit=limit, offset=offset)
    if result is None:
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


class RenameDocument(BaseModel):
    filename: str = Field(min_length=1, max_length=180)


@router.patch("/api/documents/{doc_id}", summary="修改资料名称，保留原文与向量")
def rename_document(
    doc_id: str, req: RenameDocument, current_user: dict = Depends(auth.get_current_user),
):
    try:
        renamed = document_store.rename_document(current_user["id"], doc_id, req.filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not renamed:
        raise HTTPException(status_code=404, detail="文档不存在或已被删除")
    return renamed

# ==================== 保存与复用常用资料选择 ====================


class CreateGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=document_groups.NAME_LIMIT)
    document_ids: DocumentIds


class UpdateGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(strict=True, ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=document_groups.NAME_LIMIT)
    document_ids: DocumentIds | None = None


def _group_result(operation, *args, **kwargs):
    try:
        result = operation(*args, **kwargs)
    except document_groups.GroupMissing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except document_groups.GroupConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return JSONResponse(result if result is not None else {"ok": True}, headers={"Cache-Control": "no-store"})


@router.get("/api/document-groups", summary="列出本人保存的资料组和当前文档名称")
def list_document_groups(current_user: dict = Depends(auth.get_current_user)):
    groups = document_groups.list_groups(current_user["id"])
    return JSONResponse({"groups": groups}, headers={"Cache-Control": "no-store"})


@router.post("/api/document-groups", summary="将所选文档保存为资料组")
def create_document_group(req: CreateGroup, current_user: dict = Depends(auth.get_current_user)):
    return _group_result(document_groups.create_group, current_user["id"], req.name, req.document_ids)


@router.get("/api/document-groups/{group_id}", summary="选用资料组前检查成员和版本")
def get_document_group(
    group_id: str, revision: int | None = Query(default=None, ge=1),
    current_user: dict = Depends(auth.get_current_user),
):
    return _group_result(document_groups.get_group, current_user["id"], group_id, revision)


@router.patch("/api/document-groups/{group_id}", summary="更新本人资料组名称或选择范围")
def update_document_group(group_id: str, req: UpdateGroup, current_user: dict = Depends(auth.get_current_user)):
    return _group_result(
        document_groups.update_group, current_user["id"], group_id, req.revision,
        name=req.name, ids=req.document_ids,
    )


@router.delete("/api/document-groups/{group_id}", summary="仅删除资料组，不删除原文档")
def delete_document_group(
    group_id: str, revision: int = Query(ge=1),
    current_user: dict = Depends(auth.get_current_user),
):
    return _group_result(document_groups.delete_group, current_user["id"], group_id, revision)
