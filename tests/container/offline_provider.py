"""断网容器内兼容向量和流式对话协议的临时服务。仅绑定回环地址。"""

import base64
from http.server import BaseHTTPRequestHandler
import json
import struct


class OfflineProvider(BaseHTTPRequestHandler):
    calls = 0
    chats = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/chat/completions":
            self.chat(payload)
            return
        assert self.path == "/v1/embeddings"
        OfflineProvider.calls += 1
        vector = [0.25, 1.0]
        if payload.get("encoding_format") == "base64":
            vector = base64.b64encode(struct.pack("<ff", *vector)).decode()
        body = json.dumps({
            "object": "list", "model": payload["model"],
            "data": [{"index": i, "object": "embedding", "embedding": vector}
                     for i in range(len(payload["input"]))],
            "usage": {"prompt_tokens": 10, "total_tokens": 10},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def chat(self, payload):
        OfflineProvider.chats += 1
        assert payload["stream"]
        tools = {entry["function"]["name"] for entry in payload.get("tools", [])}
        library = "isolated-library" in str(payload["messages"])
        if library:
            assert "当前账号的全部文档" in payload["messages"][0]["content"]
            assert tools == {"list_documents", "search_documents"}
            assert "登录后核对的备注" not in str(payload)
        if payload["messages"][-1]["content"] == "limit-check":
            assert not library and "找到模拟依据" not in str(payload)
            assert "web_search" in tools
            delta, finish = {"content": "尚未完成的回复"}, "length"
        elif not tools:
            info = json.loads(payload["messages"][-1]["content"])
            assert "tool_choice" not in payload
            assert "登录后核对的备注" not in str(payload)
            if info["mode"] == "passages":
                assert [e["chunk_index"] for e in info["excerpts"]] == [1, 3, 8]
                assert [e["source_number"] for e in info["excerpts"]] == [1, 2, 3]
                assert all("doc_id" not in e and "note" not in e for e in info["excerpts"])
                delta, finish = {"content": "选段核对完成。"}, "stop"
            else:
                assert info["mode"] == "overview" and len(info["excerpts"]) == 12
                assert all("unrelated" in s["content"] and s["sampled"] for s in info["excerpts"])
                delta, finish = {"content": "概览完成。"}, "stop"
        elif payload["messages"][-1]["role"] == "tool":
            text = payload["messages"][-1]["content"]
            assert "evidence" in text and "unrelated" not in text
            assert ("private-evidence" in text) is library
            catalog = json.loads(payload["messages"][-2]["content"])
            assert catalog == {"total": 1, "offset": 0, "next_offset": None,
                               "documents": [{"filename": "sample.md", "chunk_count": 1}]}
            delta, finish = {"content": "找到模拟依据。"}, "stop"
        else:
            assert tools == {"list_documents", "search_documents"}
            delta = {"tool_calls": [{
                "index": 0, "id": "call_0", "type": "function",
                "function": {"name": "list_documents", "arguments": '{"query":"SAMPLE","limit":1}'},
            }, {
                "index": 1, "id": "call_1", "type": "function",
                "function": {"name": "search_documents", "arguments": '{"query":"evidence"}'},
            }]}
            finish = "tool_calls"
        common = {"id": "local", "object": "chat.completion.chunk", "model": "offline", "created": 1}
        events = [
            {**common, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]},
            {**common, "choices": [], "usage": {"prompt_tokens": 15, "completion_tokens": 3, "total_tokens": 18}},
        ]
        body = ("".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
