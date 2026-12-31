"""会话和收藏共用的下载响应。写完临时文件后才会发送响应头。"""

from tempfile import SpooledTemporaryFile

from starlette.responses import StreamingResponse

SPOOL_LIMIT = 2 * 1024 * 1024
CHUNK_SIZE = 64 * 1024
MEDIA = {"txt": "text/plain", "json": "application/json"}


class ExportResponse(StreamingResponse):
    """发送失败或客户端断开时也关闭临时文件。"""

    def __init__(self, file, fmt, basename):
        self._file = file
        size = file.tell()
        file.seek(0)
        super().__init__(
            iter(lambda: file.read(CHUNK_SIZE), b""),
            media_type=MEDIA[fmt],
            headers={
                "Content-Disposition": f'attachment; filename="{basename}.{fmt}"',
                "Content-Length": str(size),
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            },
        )

    async def __call__(self, scope, receive, send):
        with self._file:
            await super().__call__(scope, receive, send)


def prepare(basename, fmt, parts):
    # 文件名仅来自应用内固定值，不能使用标题、搜索词、备注或原文件名。
    if fmt not in MEDIA or basename not in ("conversation", "bookmarks"):
        raise ValueError("未知导出格式")
    file = SpooledTemporaryFile(max_size=SPOOL_LIMIT, mode="w+b")
    try:
        for part in parts:
            file.write(part.encode("utf-8", errors="replace"))
        return ExportResponse(file, fmt, basename)
    except BaseException:
        file.close()
        raise
