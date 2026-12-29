"""仅在隔离的本地验证容器内执行。标准库模拟兼容向量服务，真实调用 SDK。"""

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import struct
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if os.environ.get("LOCAL_SMOKE_TEST") != "1" or os.environ.get("DB_PATH") != "/app/data/chat.db":
    raise SystemExit("仅供本地 smoke 容器使用")

BASE = "http://127.0.0.1:8000"
STATE = Path("/app/data/smoke-state.json")


def api(path, data=None, *, token=None, method=None, expected=200, upload=False):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None and not upload:
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    if upload:
        headers["Content-Type"] = "multipart/form-data; boundary=OfflineTest"
        data = (b'--OfflineTest\r\nContent-Disposition: form-data; name="file"; filename="sample.md"\r\n'
                b'Content-Type: text/plain\r\n\r\n' + data + b"\r\n--OfflineTest--\r\n")
    request = Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=20) as response:
            assert response.status == expected, (path, response.status)
            body = response.read()
            return json.loads(body) if path.startswith("/api/") else body
    except HTTPError as exc:
        assert exc.code == expected, (path, exc.code, exc.read(160))
        return None


class EmbeddingServer(BaseHTTPRequestHandler):
    calls = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        assert self.path == "/v1/embeddings"
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        EmbeddingServer.calls += 1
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


def verify():
    for _ in range(120):
        try:
            if api("/api/health")["status"] == "ok":
                break
        except URLError:
            time.sleep(0.25)
    else:
        raise RuntimeError("health check timed out")
    assert b'id="root"' in api("/")
    assert api("/api/health")["mcp_tools_count"] > 0
    api("/api/documents", expected=401)
    assert not Path("/app/.env").exists() and not Path("/run/secrets/proxy_ca").exists()
    if sys.argv[1] == "init":
        state = {"username": "local_smoke", "password": secrets.token_urlsafe(16)}
        user = api("/api/auth/register", state)["token"]
        other = api("/api/auth/register", {"username": "smoke_other", "password": secrets.token_urlsafe(16)})["token"]
        doc = api("/api/documents", b"evidence", token=user, upload=True)
        assert not doc["reused"] and EmbeddingServer.calls == 1
        copy = api("/api/documents", b"evidence", token=user, upload=True)
        assert copy["reused"] and doc["id"] == copy["id"] and EmbeddingServer.calls == 1
        chunks = f"/api/documents/{doc['id']}/chunks"
        assert api(chunks, token=user)["chunks"][0]["content"] == "evidence"
        api(chunks, token=other, expected=404)
        api("/api/documents/" + doc["id"], token=other, method="DELETE", expected=404)
        assert api("/api/documents/search?q=evidence", token=other)["documents"] == []
        STATE.write_text(json.dumps({**state, "id": doc["id"]}))
        print("PASS image startup, static assets, MCP, JWT, SDK embeddings, reuse and ownership")
    else:
        state = json.loads(STATE.read_text())
        doc_id = state.pop("id")
        user = api("/api/auth/login", state)["token"]
        docs = api("/api/documents", token=user)["documents"]
        assert len(docs) == 1 and docs[0]["id"] == doc_id
        copy = api("/api/documents", b"evidence", token=user, upload=True)
        assert copy["reused"] and copy["id"] == doc_id and EmbeddingServer.calls == 0
        print("PASS restart with persistent SQLite and zero additional embedding requests")


with ThreadingHTTPServer(("127.0.0.1", 9193), EmbeddingServer) as server:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        verify()
    finally:
        server.shutdown()
        thread.join(3)
