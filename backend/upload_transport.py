"""四个文件入口共用的读取边界。限定单次表单，不缓冲整份请求。"""

from fastapi import HTTPException, Request
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException

import auth
import rag

# 除一份文件外，只需容纳 multipart 分隔符、文件名、计划和确认字段。
FORM_OVERHEAD = 64 * 1024
_TOO_LARGE = "上传请求过大，请每次提交一个不超过 10 MiB 的文件"


class _FileRequest(Request):
    exceeded = False

    def form(self, **options):
        # 沿用 FastAPI 的表单校验与 UploadFile 清理流程，收紧单次提交的文件数。
        options["max_files"] = min(1, options.get("max_files", 1))
        options["max_fields"] = min(8, options.get("max_fields", 8))
        return super().form(**options)

    async def stream(self):
        size = 0
        async for part in super().stream():
            size += len(part)
            if size > rag.MAX_FILE_SIZE + FORM_OVERHEAD:
                self.exceeded = True
                # 让 Starlette 在解析中止时关闭已创建的临时文件，包括旧版解析器。
                raise MultiPartException(_TOO_LARGE)
            yield part


class UploadRoute(APIRoute):
    def get_route_handler(self):
        endpoint = super().get_route_handler()

        async def checked(request: Request):
            # FastAPI 通常先解析 Form 再执行依赖。提前核验，原依赖仍在读取后复核账号。
            await auth.verify_upload_user(request)
            length = request.headers.get("content-length")
            if length is not None:
                try:
                    length = int(length)
                    if length < 0:
                        raise ValueError
                except ValueError:
                    raise HTTPException(400, "上传请求长度无效") from None
                if length > rag.MAX_FILE_SIZE + FORM_OVERHEAD:
                    raise HTTPException(413, _TOO_LARGE)
            content_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
            if content_type.lower() != "multipart/form-data":
                raise HTTPException(415, "请使用 multipart/form-data 上传单个文件")
            bounded = _FileRequest(request.scope, receive=request.receive)
            try:
                return await endpoint(bounded)
            except StarletteHTTPException:
                if bounded.exceeded:
                    raise HTTPException(413, _TOO_LARGE) from None
                raise

        return checked
