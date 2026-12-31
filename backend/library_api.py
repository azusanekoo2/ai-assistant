"""资料目录、组合筛选和所选资料校验。搜索词和页游标只放请求正文。"""

from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

import auth
from document_focus import DocumentId, DocumentIds
import document_listing
import document_store

router = APIRouter()


def _private(data):
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/api/documents", summary="获取本人的知识库文档列表与待处理任务")
def list_documents(
    limit: int | None = Query(default=None, ge=1, le=document_listing.MAX_PAGE),
    current_user: dict = Depends(auth.get_current_user),
):
    return _private(document_listing.first_page(current_user["id"], limit))


class Cursor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: DocumentId
    created_at: str = Field(min_length=1, max_length=128)


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=document_listing.PAGE_SIZE, strict=True, ge=1, le=document_listing.MAX_PAGE)
    cursor: Cursor | None = None
    query: str = Field(default="", max_length=120)
    search_in: Literal["all", "filename", "content"] = "all"
    file_type: Literal["md", "txt", "pdf", "docx"] | None = None
    index_mode: Literal["keyword", "hybrid"] | None = None
    saved: Literal["bookmarks", "notes"] | None = None


@router.post("/api/documents/page", summary="按游标浏览、搜索和筛选本人资料")
def library_page(req: Page, current_user: dict = Depends(auth.get_current_user)):
    return _private(document_listing.page(current_user["id"], **req.model_dump()))


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_ids: DocumentIds


@router.post("/api/documents/resolve", summary="按当前账号补齐所选资料的最新元信息")
def resolve_selection(req: Selection, current_user: dict = Depends(auth.get_current_user)):
    # 消失和无权访问的资料均省略。客户端必须逐项核对，缺少任何一份时不能提交所选范围。
    docs = document_listing.list_documents(current_user["id"], document_ids=req.document_ids)
    return _private({"documents": docs})


@router.get("/api/documents/duplicates", summary="只读检查当前账号中片段完全相同的资料")
def duplicates(details: bool = False, current_user: dict = Depends(auth.get_current_user)):
    return _private(document_store.duplicate_groups(current_user["id"], details=details))
