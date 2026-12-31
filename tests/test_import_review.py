"""导入前检查没有写入和计费。确认操作再次检查账号、文件、方式和模型。"""

import math
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db
import rag
import upload_index
from tests.container.pdf_fixture import pdf


class ImportReviewFixture(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "DB_PATH": str(Path(root) / "review.db"), "JWT_SECRET_KEY": secrets.token_urlsafe(36),
            "PYTHON_DOTENV_DISABLED": "1", "EMBEDDING_API_KEY": "private-key",
            "EMBEDDING_MODEL": "model-1", "EMBEDDING_BASE_URL": "http://private-base/v1/",
            "EMBEDDING_REVISION": "r1",
        }))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(name, "unused")["id"] for name in ("reader", "other")]
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.embed.return_value = ([[0.5, 0.8]], "model-1")
        self.raw = "请按手册核对照明".encode()

    def call(self, action="inspect", *, user=None, name="说明.txt", raw=None, fields=None, code=200, background=False):
        headers = {}
        if user != "":
            headers["Authorization"] = "Bearer " + auth.create_access_token(user or self.a, "user")
        if background:
            headers["Prefer"] = "respond-async"
        res = self.client.post(
            f"/api/documents/import/{action}", files={"file": (name, self.raw if raw is None else raw)},
            data=fields or {}, headers=headers,
        )
        self.assertEqual(res.status_code, code, res.content[:200])
        for secret in ("private-key", "private-base", "error-text", "fingerprint", "source_key"):
            self.assertNotIn(secret, res.text)
        self.assertEqual(res.headers["cache-control"], "no-store")
        return res.json()

    def confirm(self, plan, mode="hybrid", **options):
        return self.call("confirm", fields={"mode": mode, "confirmed": "true", "plan_id": plan}, **options)

    def clean(self):
        self.assertEqual(db.list_documents(self.a), [])
        self.assertEqual(db.list_documents(self.b), [])
        self.embed.assert_not_awaited()
        with db.get_conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM document_uploads").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM doc_chunks").fetchone()[0], 0)


class ImportReviewTests(ImportReviewFixture):
    def test_file_formats_and_bounded_first_middle_last_without_writes(self):
        self.assertTrue(self.client.get("/api/health").json()["import_review"])
        for raw, name, encoding in (
            (self.raw, "file.txt", "UTF-8"), (b"\xef\xbb\xbf" + self.raw, "file.md", "UTF-8 BOM"),
            (self.raw.decode().encode("gb18030"), "file.txt", "GB18030"),
            (pdf("one", "", "two"), "file.PDF", "PDF"),
            (b"x" * 82_000, "large.txt", "UTF-8"),
        ):
            result = self.call(raw=raw, name=name)
            text = rag.extract_text(name, raw)
            chunks = rag.split_text(text)
            n = len(chunks)
            self.assertEqual(result["format"], encoding)
            self.assertEqual(result["characters"], len(text))
            self.assertEqual(result["index_characters"], sum(map(len, chunks)))
            self.assertEqual(result["chunk_count"], n)
            self.assertEqual(result["samples"], [
                {"chunk_index": i + 1, "content": chunks[i], **({"pdf_pages": [1, 3]} if encoding == "PDF" else {})}
                for i in sorted({0, (n - 1) // 2, n - 1})
            ])
            self.assertFalse(result["warnings"])
            for mode in ("hybrid", "keyword"):
                option = result["options"][mode]
                self.assertEqual(option["status"], "new")
                self.assertEqual(option["batches"], math.ceil(n / rag.EMBED_BATCH_SIZE) if mode == "hybrid" else 0)
                self.assertRegex(option["plan_id"], r"^[0-9a-f]{64}$")
        self.clean()

    def test_broken_or_suspicious_inputs_never_create_a_lease(self):
        for raw, name in ((b"bad", "1.pdf"), (pdf(), "empty.pdf"), (pdf("test", locked=True), "locked.pdf"),
                          (b"", "empty.txt"), (b"x", "bad.dat"), (b"\t", "blank.md")):
            self.call(raw=raw, name=name, code=400)
        with patch.object(rag, "MAX_FILE_SIZE", 3):
            self.call(raw=b"1234", code=400)
        with patch.object(rag, "split_text", side_effect=RuntimeError("error-text")):
            self.call(code=500)
        self.assertTrue(self.call(raw=b"abc\x00f")["warnings"])
        self.assertTrue(self.call(raw=b"\xff")["warnings"])
        self.call(user="", code=401)
        self.clean()

    def test_form_requires_exact_confirmation_before_cost_or_creation(self):
        plan = self.call()["options"]["hybrid"]["plan_id"]
        fields = {"mode": "hybrid", "confirmed": "true", "plan_id": plan}
        for key in fields:
            self.call("confirm", fields={k: v for k, v in fields.items() if k != key}, code=422)
        for changes in ({"confirmed": "false"}, {"confirmed": "1"}, {"mode": "other"}, {"plan_id": "bad"}):
            self.call("confirm", fields={**fields, **changes}, code=422)
        self.confirm(plan, user="", code=401)
        self.confirm(plan, user=self.b, code=409)
        self.confirm(plan, name="改名.txt", code=409)
        self.confirm(plan, raw=b"other", code=409)
        self.confirm(plan, raw=b" " + self.raw, code=409)
        self.confirm(plan, mode="keyword", code=409)
        self.confirm("0" * 64, code=409)
        self.clean()

    def test_diff_in_provider_revision_parser_or_batches_requires_another_check(self):
        plan = self.call()["options"]["hybrid"]["plan_id"]
        for key in ("EMBEDDING_BASE_URL", "EMBEDDING_REVISION", "EMBEDDING_MODEL"):
            with patch.dict(os.environ, {key: "new"}):
                self.confirm(plan, code=409)
        with patch.object(rag, "EMBED_BATCH_SIZE", 4):
            self.confirm(plan, code=409)
        with patch.object(upload_index, "PARSER_REVISION", "future"):
            self.confirm(plan, code=409)
        with patch.object(rag, "split_text", return_value=["changed"]):
            self.confirm(plan, code=409)
        self.clean()

    def test_same_chunks_share_batch_group_only_within_account_and_preserve_first_name(self):
        first = self.call()
        variant = self.call(name="other.md", raw=b"\xef\xbb\xbf" + self.raw + b"\n")
        second = self.call(user=self.b)
        self.assertEqual(first["group"], variant["group"])
        self.assertNotEqual(first["group"], second["group"])
        self.assertNotEqual(first["group"], self.call(raw=b"other")["group"])
        self.assertNotEqual(first["options"], second["options"])
        self.assertNotEqual(first["options"], variant["options"])
        self.clean()
        plan = first["options"]["hybrid"]["plan_id"]
        doc = self.confirm(plan)
        self.assertFalse(doc["reused"])
        self.assertEqual(self.embed.await_count, 1)
        check = self.call(raw=b"\n" + self.raw)
        self.assertEqual(check["options"]["hybrid"],
                         {"id": doc["id"], "filename": "说明.txt", "status": "completed"})
        self.assertEqual(check["options"]["keyword"]["status"], "new")
        self.assertEqual(second, self.call(user=self.b))
        # 两个标签页先检查再依次确认时，后提交者直接复用。
        reused = self.confirm(variant["options"]["hybrid"]["plan_id"], name="other.md",
                              raw=b"\xef\xbb\xbf" + self.raw + b"\n")
        self.assertTrue(reused["reused"])
        self.assertEqual(reused["id"], doc["id"])
        self.assertEqual(self.embed.await_count, 1)
        self.assertEqual(len(db.list_documents(self.a)), 1)
        self.assertFalse(db.list_documents(self.b))

    def test_pending_is_read_only_and_never_discloses_receipt(self):
        _, task = rag._prepare_upload(self.a, "other.txt", self.raw)
        with db.get_conn() as conn:
            task.claim(conn)
            snapshot = dict(conn.execute("SELECT * FROM document_uploads").fetchone())
        result = self.call()
        self.assertEqual(result["options"]["hybrid"], {"status": "pending"})
        self.assertNotIn(task.upload_id, str(result))
        self.assertNotIn(task.fingerprint, str(result))
        self.assertEqual(self.call(user=self.b)["options"]["hybrid"]["status"], "new")
        with db.get_conn() as conn:
            self.assertEqual(snapshot, dict(conn.execute("SELECT * FROM document_uploads").fetchone()))
            conn.execute("UPDATE document_uploads SET expires_at=0")
        self.assertEqual(self.call()["options"]["hybrid"]["status"], "new")
        self.embed.assert_not_awaited()

    def test_keyword_mode_never_requires_or_sends_to_embedding_provider(self):
        first = self.call()
        plan = first["options"]["keyword"]["plan_id"]
        with patch.dict(os.environ, EMBEDDING_API_KEY="", EMBEDDING_MODEL="new", EMBEDDING_REVISION="future"):
            preview = self.call()
            self.assertEqual(preview["options"]["hybrid"], {"status": "unavailable"})
            self.assertEqual(preview["options"]["keyword"]["plan_id"], plan)
            self.confirm(plan, mode="hybrid", code=409)
            result = self.confirm(plan, mode="keyword", background=True)
            self.assertEqual(result["index_mode"], "keyword")
            self.assertEqual(self.call()["options"]["keyword"]["status"], "completed")
        self.assertEqual(self.call()["options"]["hybrid"]["status"], "new")
        self.embed.assert_not_awaited()

    def test_checked_background_upload_resumes_with_existing_owner_only_api(self):
        plan = self.call()["options"]["hybrid"]["plan_id"]
        task = self.confirm(plan, background=True, code=202)
        self.assertEqual(task["status"], "pending")
        self.assertEqual(self.embed.await_count, 1)
        path = "/api/documents/uploads/" + task["upload_id"]
        for user, status in ((self.a, 200), (self.b, 404)):
            response = self.client.get(path, headers={"Authorization": "Bearer " + auth.create_access_token(user, "u")})
            self.assertEqual(response.status_code, status)
            if status == 200:
                self.assertEqual(response.json()["status"], "completed")
        existing = self.call()["options"]["hybrid"]["id"]
        self.assertEqual(self.confirm(plan)["id"], existing)
        self.assertEqual(self.embed.await_count, 1)
