"""仅供测试的 OpenAI 流对象。先请求工具，随后返回可用于页面操作的固定回复。"""

import json
from types import SimpleNamespace as NS


class FakeStream:
    def __init__(self, events):
        self.events = events

    async def __aiter__(self):
        for event in self.events:
            yield event

    async def close(self):
        pass


class OfflineChat:
    def __init__(self, query="值班", override=None):
        self.query = query
        self.override = override
        self.requests = []
        self.chat = NS(completions=self)

    async def create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        if "tools" not in kwargs:
            payload = json.loads(kwargs["messages"][-1]["content"])
            indices = "、".join(str(e["chunk_index"]) for e in payload["excerpts"])
            delta = NS(tool_calls=None, content="根据选定原文作答，已读取片段 " + indices + "。")
        elif kwargs["messages"][-1]["role"] == "tool":
            delta = NS(tool_calls=None, content="请核对值班手册。\n\n```python\nprint(42)\n```")
        else:
            args = {"query": self.query}
            if self.override:
                args.update(self.override)
            functions = [
                NS(name="list_documents", arguments="{}"),
                NS(name="search_documents", arguments=json.dumps(args, ensure_ascii=False)),
            ]
            delta = NS(content=None, tool_calls=[
                NS(id=f"call_{i}", index=i, function=fn) for i, fn in enumerate(functions)
            ])
        return FakeStream([
            NS(choices=[NS(delta=delta, finish_reason="tool_calls" if delta.tool_calls else "stop")], usage=None),
            NS(choices=[], usage=NS(prompt_tokens=12, completion_tokens=3)),
        ])
