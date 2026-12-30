"""API 响应隐私。直接包装 ASGI 头帧，保留聊天流的断连和背压语义。"""

from starlette.datastructures import MutableHeaders


class PrivateResponses:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)

        async def private_send(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        await self.app(scope, receive, private_send)


def validation_details(exc):
    """校验失败只暴露字段位置、稳定错误类型和框架提示，不原样回显输入或额外字段名。"""
    details = []
    for err in exc.errors():
        location = err.get("loc", ())
        if err["type"] == "extra_forbidden":
            location = location[:-1]
        details.append({"loc": list(location), "type": err["type"], "msg": err["msg"]})
    return details
