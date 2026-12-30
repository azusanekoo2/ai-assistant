"""仅显式确认的语义升级能调用模型。保留 ID、引用、名称和失败前的关键词资料。"""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db
import rag


class SemanticCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "semantic.db"),
                                     EMBEDDING_MODEL="example", EMBEDDING_BASE_URL="https://local.invalid",
                                     JWT_SECRET_KEY="b" * 48, EMBEDDING_REVISION="", EMBEDDING_API_KEY="offline",
                                     PYTHON_DOTENV_DISABLED="1"))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(name, "unused")["id"] for name in ("alice", "bob")]
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.embed.side_effect = self.vectors
        self.raw = ("值班手册\n\n" + "z" * 2000).encode()
        self.doc = self.send("/keyword", files={"file": ("original.md", self.raw)}).json()
        self.doc_id = self.doc["id"]
        self.route = "/" + self.doc_id + "/semantic"
        self.plan = self.detail()["semantic_upgrade"]
        self.confirm = {"confirmed": True, "plan_id": self.plan["plan_id"]}

    @staticmethod
    async def vectors(texts):
        return [[1.0, 2.0] for _ in texts], "example"

    def send(self, path, method="post", user=None, background=False, **options):
        headers = {"Authorization": f"Bearer {auth.create_access_token(user or self.a, 'owner')}"}
        if background:
            headers["Prefer"] = "respond-async"
        return self.client.request(method, "/api/documents" + path, headers=headers, **options)

    def upgrade(self, **opts):
        return self.send(self.route, json=self.confirm, **opts)

    def detail(self):
        return self.send("/" + self.doc_id + "/chunks", "get").json()
