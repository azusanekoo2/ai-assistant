"""重复上传状态只读接口、失效边界和旧库升级。"""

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
import upload_index


class UploadStatusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "upload.db"
        self.enterContext(patch.dict(os.environ, DB_PATH=str(self.path), JWT_SECRET_KEY="x" * 40))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(name, "hash")["id"] for name in ("a", "b")]
        self.auth_a = {"Authorization": f"Bearer {auth.create_access_token(self.a, 'a')}"}
        self.auth_b = {"Authorization": f"Bearer {auth.create_access_token(self.b, 'b')}"}
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))
        self.embed.return_value = ([[1.0]], rag.get_embedding_config()[2])
        self.enterContext(patch.object(rag, "WAIT_SECONDS", 0))
        self.file = {"file": ("renamed.txt", b"evidence")}
        self.claim = self.reserve()

    def reserve(self):
        _, claim = rag._prepare_upload(self.a, "a.txt", b"evidence")
        with db.get_conn() as conn:
            claim.claim(conn)
        return claim

    def conflict(self):
        res = self.client.post("/api/documents", headers=self.auth_a, files=self.file)
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.headers["Retry-After"], "5")
        self.assertEqual(res.headers["Cache-Control"], "no-store")
        self.assertIsInstance(res.json()["detail"], str)
        self.assertEqual(res.json()["status"], "pending")
        self.assertNotIn(self.claim.owner, res.text)
        self.assertNotIn(self.claim.fingerprint, res.text)
        return "/api/documents/uploads/" + res.json()["upload_id"]

    def test_pending_completed_delete_and_foreign_account(self):
        url = self.conflict()
        self.assertEqual(self.client.get(url).status_code, 401)
        other = self.client.get(url, headers=self.auth_b)
        self.assertEqual(other.status_code, 404)
        self.assertEqual(other.json(), self.client.get(url + "0", headers=self.auth_b).json())
        status = self.client.get(url, headers={**self.auth_a, "Origin": "http://localhost:5173"})
        self.assertIn("retry-after", status.headers["access-control-expose-headers"].lower())
        self.assertEqual(status.headers["Retry-After"], "5")
        self.assertEqual(status.json(), {"status": "pending"})
        self.embed.assert_not_awaited()

        # 另一用户同内容独立入库，无法观察 A 的处理中任务。
        other_doc = self.client.post("/api/documents", headers=self.auth_b, files=self.file).json()
        self.assertFalse(other_doc["reused"])
        self.assertEqual(self.client.get(url, headers=self.auth_b).status_code, 404)
        doc = db.create_document_with_chunks(
            self.a, "a.txt", 8, rag.get_embedding_config()[2], ["evidence"], [[1.0]], upload=self.claim
        )
        db.init_db()
        result = self.client.get(url, headers=self.auth_a)
        self.assertEqual(result.json(), {"status": "completed", "document": dict(doc, reused=True)})
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertNotIn("Retry-After", result.headers)
        self.assertEqual(self.client.get(url, headers=self.auth_b).status_code, 404)
        self.assertTrue(db.delete_document(doc["id"], self.a))
        self.assertEqual(self.client.get(url, headers=self.auth_a).status_code, 404)
        self.assertEqual(db.list_documents(self.b)[0]["id"], other_doc["id"])
        self.embed.assert_awaited_once()

    def test_expiry_takeover_failure_and_retry(self):
        url = self.conflict()
        with db.get_conn() as conn:
            conn.execute("UPDATE document_uploads SET expires_at = 0 WHERE user_id = ?", (self.a,))
        expired = self.client.get(url, headers=self.auth_a)
        self.assertEqual(expired.json(), {"status": "expired"})
        self.assertNotIn("Retry-After", expired.headers)
        self.claim = self.reserve()
        replacement = self.conflict()
        self.assertNotEqual(replacement, url)
        self.assertEqual(self.client.get(url, headers=self.auth_a).status_code, 404)
        with db.get_conn() as conn:
            self.claim.release(conn)
        self.assertEqual(self.client.get(replacement, headers=self.auth_a).status_code, 404)
        self.embed.assert_not_awaited()
        retry = self.client.post("/api/documents", headers=self.auth_a, files=self.file)
        self.assertFalse(retry.json()["reused"])
        self.embed.assert_awaited_once()
        self.assertEqual(self.client.get(replacement, headers=self.auth_a).status_code, 404)

    def test_migrate_existing_uploads_keeps_lease_and_document(self):
        original = self.client.post("/api/documents", headers=self.auth_b, files=self.file).json()
        with db.get_conn() as conn:
            conn.execute("DROP INDEX idx_upload_status")
            conn.execute("ALTER TABLE document_uploads DROP COLUMN upload_id")
        db.init_db()
        url = self.conflict()
        db.init_db()
        self.assertEqual(url, self.conflict())
        copied = self.client.post("/api/documents", headers=self.auth_b, files=self.file)
        self.assertEqual(copied.json(), dict(original, reused=True))
        self.embed.assert_awaited_once()

    def test_inconsistent_owner_never_publishes(self):
        with self.assertRaises(RuntimeError):
            db.create_document_with_chunks(
                self.b, "b.txt", 8, "model", ["evidence"], [[1.0]], upload=self.claim
            )
        self.assertFalse(db.list_documents(self.b))
        self.assertTrue(self.conflict())

    def test_provider_errors_do_not_disclose_credentials(self):
        self.embed.side_effect = OSError("sensitive-provider-detail")
        res = self.client.post("/api/documents", headers=self.auth_b, files=self.file)
        self.assertEqual(res.status_code, 502)
        self.assertNotIn("sensitive", res.text)
        self.assertFalse(db.list_documents(self.b))
