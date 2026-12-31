"""个人收藏接口。只有明确打开收藏或编辑器时返回备注正文。"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

import auth
import bookmark_export
import bookmark_store
from document_focus import DocumentIds

router = APIRouter(tags=["原文收藏"])


class Save(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_id: str = Field(min_length=1, max_length=128)
    chunk_index: int = Field(strict=True, ge=1, le=2**31 - 1)
    note: str = Field(default="", max_length=bookmark_store.NOTE_LIMIT)


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(max_length=bookmark_store.NOTE_LIMIT)
    revision: int = Field(strict=True, ge=1)


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", max_length=120)
    document_ids: DocumentIds | None = None
    only_notes: StrictBool = False


class Search(Filters):
    offset: int = Field(default=0, strict=True, ge=0, le=10_000_000)
    limit: int = Field(default=12, strict=True, ge=1, le=30)


class Export(Filters):
    plan_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    format: Literal["txt", "json"]
    include_content: StrictBool = False
    include_notes: StrictBool = False
    confirmed: StrictBool


def _run(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except bookmark_store.BookmarkMissing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except bookmark_store.BookmarkConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/api/documents/{doc_id}/chunks/{chunk_index}/bookmark", summary="读取本人指定片段及最新收藏信息")
def locate(
    doc_id: str,
    chunk_index: int = Path(ge=1, le=2**31 - 1),
    current_user: dict = Depends(auth.get_current_user),
):
    return _run(bookmark_store.locate, current_user["id"], doc_id, chunk_index)


@router.post("/api/bookmarks/search", summary="在本人收藏的文件名、原文和备注中搜索")
def search(req: Search, current_user: dict = Depends(auth.get_current_user)):
    return _run(bookmark_store.search, current_user["id"], **req.model_dump())


@router.post("/api/bookmarks/export/preview", summary="核对本人收藏导出的匹配数量与版本")
def preview_export(req: Filters, current_user: dict = Depends(auth.get_current_user)):
    return _run(bookmark_export.preview, current_user["id"], **req.model_dump())


@router.post("/api/bookmarks/export", summary="下载已核对的本人收藏")
def export_bookmarks(req: Export, current_user: dict = Depends(auth.get_current_user)):
    if not req.confirmed:
        raise HTTPException(status_code=400, detail="请先确认导出范围")
    try:
        return _run(bookmark_export.prepare, current_user["id"], **req.model_dump(exclude={"confirmed"}))
    except OSError:
        raise HTTPException(status_code=503, detail="暂时无法生成导出文件，请稍后重试") from None


@router.post("/api/bookmarks", summary="收藏原文片段，可选私人备注")
def create(req: Save, current_user: dict = Depends(auth.get_current_user)):
    return _run(bookmark_store.create, current_user["id"], req.doc_id, req.chunk_index, req.note)


@router.patch("/api/bookmarks/{bookmark_id}", summary="更新当前账号的私人备注")
def edit(bookmark_id: str, req: Edit, current_user: dict = Depends(auth.get_current_user)):
    return _run(bookmark_store.update, current_user["id"], bookmark_id, req.revision, req.note)


@router.delete("/api/bookmarks/{bookmark_id}", summary="取消收藏并移除其备注")
def remove(bookmark_id: str, revision: int = Query(ge=1), current_user: dict = Depends(auth.get_current_user)):
    return _run(bookmark_store.delete, current_user["id"], bookmark_id, revision)
