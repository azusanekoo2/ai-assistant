"""当前账号的会话列表、标题与置顶管理、历史消息分页。"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

import auth
import db
import session_export
import session_listing
import session_store

router = APIRouter(tags=["会话"])


def _private(data):
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/api/sessions", summary="获取或搜索当前用户的历史会话列表")
def list_sessions(
    q: str = "",
    current_user: dict = Depends(auth.get_current_user),
    limit: int | None = Query(default=None, ge=1, le=session_listing.MAX_PAGE),
):
    keyword = q.strip()
    user_id = current_user["id"]
    if limit is not None:
        return _private(session_listing.page(user_id, limit=limit, query=keyword))
    sessions = db.search_sessions(user_id, keyword) if keyword else db.list_sessions(user_id)
    return _private({"sessions": sessions})


class SessionCursor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pinned: StrictBool
    updated_at: str = Field(min_length=1, max_length=80)
    id: str = Field(min_length=1, max_length=128)


class SessionPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = ""
    limit: int = Field(default=session_listing.PAGE_SIZE, strict=True, ge=1, le=session_listing.MAX_PAGE)
    cursor: SessionCursor | None = None


@router.post("/api/sessions/page", summary="按置顶与最近活动顺序分批读取本人对话或搜索结果")
def session_page(req: SessionPage, current_user: dict = Depends(auth.get_current_user)):
    return _private(session_listing.page(current_user["id"], **req.model_dump()))


class SessionSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1)


@router.post("/api/sessions/search", summary="在请求正文中提交历史对话搜索词")
def search_sessions(req: SessionSearch, current_user: dict = Depends(auth.get_current_user)):
    return _private({"sessions": db.search_sessions(current_user["id"], req.query)})


class SessionChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=session_store.TITLE_LIMIT)
    pinned: StrictBool | None = None
    revision: int = Field(strict=True, ge=1)


@router.get("/api/sessions/{session_id}", summary="核对本人会话标题、版本和已保存消息数")
def session_details(session_id: str, current_user: dict = Depends(auth.get_current_user)):
    details = session_store.details(current_user["id"], session_id)
    if details is None:
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return _private(details)


@router.patch("/api/sessions/{session_id}", summary="更新本人会话标题或置顶状态")
def change_session(session_id: str, req: SessionChange, current_user: dict = Depends(auth.get_current_user)):
    try:
        updated = session_store.update_session(
            current_user["id"], session_id, req.revision, title=req.title, pinned=req.pinned,
        )
    except session_store.SessionChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not updated:
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return _private(updated)


@router.delete("/api/sessions/{session_id}", summary="删除当前用户的指定会话")
def delete_session(
    session_id: str,
    revision: int | None = Query(default=None, ge=1),
    current_user: dict = Depends(auth.get_current_user),
):
    try:
        deleted = db.delete_session(session_id=session_id, user_id=current_user["id"], expected=revision)
    except session_store.SessionChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return _private({"deleted": True, "id": session_id})


@router.get("/api/sessions/{session_id}/export", summary="下载本人已保存的单次对话")
def export_session(
    session_id: str,
    fmt: Literal["txt", "json"] = Query(default="txt", alias="format"),
    revision: int | None = Query(default=None, ge=1),
    include_sources: bool = False,
    current_user: dict = Depends(auth.get_current_user),
):
    try:
        response = session_export.prepare(
            current_user["id"], session_id, revision=revision, fmt=fmt, include_sources=include_sources,
        )
    except session_store.SessionChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except OSError:
        raise HTTPException(status_code=503, detail="暂时无法生成导出文件，请稍后重试") from None
    if response is None:
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return response


@router.get("/api/sessions/{session_id}/messages", summary="获取当前用户指定会话的历史消息")
def get_session_messages(
    session_id: str,
    current_user: dict = Depends(auth.get_current_user),
    limit: int | None = Query(default=None, ge=1, le=100),
    before_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
    after_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
    around_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
):
    if sum(cursor is not None for cursor in (before_id, after_id, around_id)) > 1:
        raise HTTPException(status_code=400, detail="每次只能指定一个消息位置")
    page = db.message_page(current_user["id"], session_id, limit=limit, before_id=before_id,
                           after_id=after_id, around_id=around_id)
    if page is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return _private(page)
