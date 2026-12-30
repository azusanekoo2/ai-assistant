"""后端全链路集成与安全测试：老库迁移、JWT 隔离、会话搜索、SSRF 防护、流式 Token 与多工具闭环。"""

import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient


class TestBackendApiAndSecurity(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, REGISTRATION_MODE="open", PYTHON_DOTENV_DISABLED="1"))
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_db = Path(self._tmpdir.name) / "test.db"
        os.environ["DB_PATH"] = str(self.tmp_db)
        os.environ["JWT_SECRET_KEY"] = "ci-unit-test-secret-key-at-least-32-bytes-long!"
        os.environ["DEEPSEEK_API_KEY"] = "sk-test-mock-key"

        # 构造阶段 3 老版本表结构，验证 init_db 平滑补列与首位用户认领
        conn = sqlite3.connect(self.tmp_db)
        conn.executescript(
            """
            CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, sources_json TEXT, created_at TEXT NOT NULL);
            CREATE TABLE documents (id TEXT PRIMARY KEY, filename TEXT NOT NULL, file_size INTEGER NOT NULL, chunk_count INTEGER NOT NULL, embedding_model TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE doc_chunks (id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, content TEXT NOT NULL, embedding BLOB NOT NULL);
            INSERT INTO sessions VALUES ('legacy_s1', '老对话', '2026-12-16T00:00:00+00:00', '2026-12-16T00:00:00+00:00');
            INSERT INTO messages (session_id, role, content, sources_json, created_at) VALUES ('legacy_s1', 'user', '阶段3的历史提问', NULL, '2026-12-16T00:00:00+00:00');
            INSERT INTO documents VALUES ('legacy_d1', '老手册.md', 100, 1, 'gemini-embedding-001', '2026-12-16T00:00:00+00:00');
            INSERT INTO doc_chunks (doc_id, chunk_index, content, embedding) VALUES ('legacy_d1', 1, '老手册机密', X'0000803F00000000');
            """
        )
        conn.commit()
        conn.close()

        import db
        import main
        import web_tools

        db.init_db(db_path=self.tmp_db)
        self.db = db
        self.main = main
        self.web_tools = web_tools
        self.client = TestClient(main.app)

    def tearDown(self):
        self._tmpdir.cleanup()

    def test_auth_isolation_and_session_search(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertEqual(self.client.get("/api/sessions").status_code, 401)

        reg_a = self.client.post("/api/auth/register", json={"username": "Alice", "password": "password123"})
        self.assertEqual(reg_a.status_code, 200)
        headers_a = {"Authorization": f"Bearer {reg_a.json()['token']}"}

        # 重复注册 409，错误密码 401
        self.assertEqual(
            self.client.post("/api/auth/register", json={"username": "alice", "password": "password456"}).status_code,
            409,
        )
        self.assertEqual(
            self.client.post("/api/auth/login", json={"username": "alice", "password": "wrong"}).status_code,
            401,
        )

        # 首位用户认领老会话与文档，且正文搜索命中
        self.assertTrue(any(s["id"] == "legacy_s1" for s in self.client.get("/api/sessions", headers=headers_a).json()["sessions"]))
        self.assertTrue(any(s["id"] == "legacy_s1" for s in self.client.get("/api/sessions?q=历史提问", headers=headers_a).json()["sessions"]))
        self.assertTrue(any(d["id"] == "legacy_d1" for d in self.client.get("/api/documents", headers=headers_a).json()["documents"]))

        # 第二位用户 Bob 严格隔离，越权全 404
        reg_b = self.client.post("/api/auth/register", json={"username": "bob_user", "password": "password123"})
        headers_b = {"Authorization": f"Bearer {reg_b.json()['token']}"}
        self.assertEqual(self.client.get("/api/sessions?q=历史提问", headers=headers_b).json()["sessions"], [])
        self.assertEqual(self.db.get_all_chunks(user_id=reg_b.json()["user"]["id"]), [])
        self.assertEqual(self.client.get("/api/sessions/legacy_s1/messages", headers=headers_b).status_code, 404)
        self.assertEqual(self.client.delete("/api/documents/legacy_d1", headers=headers_b).status_code, 404)

    def test_ssrf_guard_and_html_clean(self):
        for bad in (
            "file:///etc/passwd",
            "http://localhost:8000/",
            "http://127.0.0.1/",
            "http://10.140.0.2/",
            "http://169.254.169.254/computeMetadata/v1/",
            "http://metadata.google.internal/",
        ):
            with self.assertRaises(ValueError):
                self.web_tools.validate_public_url(bad)

        self.assertEqual(self.web_tools.validate_public_url("https://8.8.8.8/ok"), "https://8.8.8.8/ok")

        title, text = self.web_tools.extract_clean_text_from_html(
            "<html><head><title>文章</title></head><body><nav>菜单</nav><article><p>正文</p><script>bad()</script></article></body></html>"
        )
        self.assertEqual(title, "文章")
        self.assertIn("正文", text)
        self.assertNotIn("bad()", text)
        self.assertNotIn("菜单", text)

    def test_streaming_tool_call_and_token_usage(self):
        reg = self.client.post("/api/auth/register", json={"username": "stream_user", "password": "password123"})
        headers = {"Authorization": f"Bearer {reg.json()['token']}"}

        async def fake_web_search(query: str, max_results: int = 5):
            return [{"type": "web", "title": "Python 文档", "url": "https://docs.python.org/", "content": "官方说明"}]

        class FakeStream:
            def __init__(self, items):
                self._items = items
                self._i = 0

            def __aiter__(self):
                return self

            async def __anext__(self):
                if self._i >= len(self._items):
                    raise StopAsyncIteration
                item = self._items[self._i]
                self._i += 1
                return item

            async def close(self):
                pass

        state = {"round": 0}

        class FakeCompletions:
            async def create(self, **kwargs):
                state["round"] += 1
                if state["round"] == 1:
                    return FakeStream(
                        [
                            SimpleNamespace(
                                choices=[
                                    SimpleNamespace(
                                        finish_reason="tool_calls",
                                        delta=SimpleNamespace(
                                            content=None,
                                            tool_calls=[
                                                SimpleNamespace(
                                                    index=0,
                                                    id="call_1",
                                                    function=SimpleNamespace(
                                                        name="web_search",
                                                        arguments='{"query": "Python"}',
                                                    ),
                                                )
                                            ],
                                        )
                                    )
                                ],
                                usage=None,
                            ),
                            SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20)),
                        ]
                    )
                return FakeStream(
                    [
                        SimpleNamespace(
                            choices=[SimpleNamespace(finish_reason="stop", delta=SimpleNamespace(content="总结回答", tool_calls=None))],
                            usage=None,
                        ),
                        SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=150, completion_tokens=30)),
                    ]
                )

        orig_search = self.web_tools.web_search
        orig_client = self.main.get_deepseek_client
        self.web_tools.web_search = fake_web_search
        self.main.get_deepseek_client = lambda: (
            SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())),
            "deepseek-chat",
        )
        try:
            resp = self.client.post("/api/chat", headers=headers, json={"message": "搜一下 Python"})
            self.assertEqual(resp.status_code, 200)
            events = [
                json.loads(block.strip()[6:])
                for block in resp.text.split("\n\n")
                if block.strip().startswith("data: ") and block.strip() != "data: [DONE]"
            ]
            usage_evts = [e["usage"] for e in events if "usage" in e]
            self.assertEqual(usage_evts[-1]["total_tokens"], 300)
        finally:
            self.web_tools.web_search = orig_search
            self.main.get_deepseek_client = orig_client


if __name__ == "__main__":
    unittest.main()
