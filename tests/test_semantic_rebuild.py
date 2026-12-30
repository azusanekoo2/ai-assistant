"""仅在明确授权下替换失配向量。失败、旧确认、并发和换号都不能破坏原索引。"""

import asyncio
import hashlib
import os
from unittest.mock import patch

from tests.semantic_fixtures import SemanticCase
import bookmark_store
import db
import document_groups
import document_store
import rag
import semantic_index
import upload_index


class RebuildTests(SemanticCase):
    def setUp(self):
        super().setUp()
        # 从普通混合导入开始，同时保留关键词升级场景在另一组测试中。
        self.assertTrue(db.delete_document(self.doc_id, self.a))
        self.doc = self.send("", files={"file": ("old.md", self.raw)}).json()
        self.doc_id = self.doc["id"]
        self.route = "/" + self.doc_id + "/semantic"
        self.assertTrue(self.detail()["document"]["index_compatible"])
        self.assertNotIn("semantic_rebuild", self.detail())
        self.before = db.get_all_chunks(self.a)
        self.digest = {"kind": "text", "size": len(self.raw), "sha256": hashlib.sha256(self.raw).hexdigest()}
        self.enterContext(patch.dict(os.environ, EMBEDDING_REVISION="r2"))
        self.assertFalse(self.detail()["document"]["index_compatible"])
        self.plan = self.detail()["semantic_rebuild"]
        self.confirm = {"confirmed": True, "plan_id": self.plan["plan_id"], "replace_existing": True}
        self.embed.reset_mock()
        self.embed.side_effect = self.new_vectors

    @staticmethod
    async def new_vectors(texts):
        return [[1., 0., 2.] for _ in texts], rag.get_embedding_config()[2]

    def preflight(self, user=None):
        return self.send("/preflight", json=self.digest, user=user).json()

    def assert_intact(self):
        self.assertEqual(self.before, db.get_all_chunks(self.a))
        self.assertEqual(self.preflight(), {"status": "missing"})
        self.assertEqual(self.detail()["semantic_rebuild"], self.plan)
        with patch.dict(os.environ, EMBEDDING_REVISION=""):
            self.assertTrue(self.detail()["document"]["index_compatible"])
            self.assertEqual(self.preflight()["document"]["id"], self.doc_id)
        with db.get_conn() as conn:
            self.assertEqual(upload_index.list_pending(conn, self.a), [])

    def test_explicit_replacement_only_for_owner_matching_revision_and_model(self):
        self.assertEqual(self.plan["previous_model"], "example")
        self.assertTrue(self.plan["replace_existing"])
        self.assertNotIn("local.invalid", str(self.plan))
        self.assertNotIn("semantic_upgrade", self.detail())
        self.assertEqual(self.upgrade(user=self.b).status_code, 404)
        self.assertEqual(self.send("/" + self.doc_id + "/chunks", "get", user=self.b).status_code, 404)
        for value, code in ((None, 409), (False, 409), (1, 422), ("yes", 422)):
            body = dict(self.confirm)
            if value is None:
                body.pop("replace_existing")
            else:
                body["replace_existing"] = value
            self.assertEqual(self.send(self.route, json=body).status_code, code)
        self.assertEqual(self.send(self.route, json=dict(self.confirm, confirmed=False)).status_code, 400)
        for field in ("EMBEDDING_MODEL", "EMBEDDING_BASE_URL", "EMBEDDING_REVISION"):
            with patch.dict(os.environ, **{field: "changed"}):
                self.assertEqual(self.upgrade().status_code, 409)
        with patch.dict(os.environ, EMBEDDING_API_KEY=""):
            self.assertNotIn("semantic_rebuild", self.detail())
            self.assertEqual(self.upgrade().status_code, 400)
        self.assert_intact()
        self.embed.assert_not_awaited()

    def test_preserve_groups_chunks_references_and_reuse_repeated_file_after_rebuild(self):
        group = document_groups.create_group(self.a, "交班", [self.doc_id])
        saved_note = bookmark_store.create(self.a, self.doc_id, 1, "重建后保留此备注")
        session = db.create_session(self.a)["id"]
        db.add_message(session, "assistant", "见旧版", user_id=self.a,
                       sources=[{"doc_id": self.doc_id, "chunk_index": 1, "filename": "old.md"}])
        messages = db.get_messages(session, user_id=self.a)
        document_store.rename_document(self.a, self.doc_id, "交班.md")
        response = self.upgrade(background=True)
        self.assertEqual(response.status_code, 202, response.text)
        status = "/uploads/" + response.json()["upload_id"]
        saved = self.send(status, "get").json()["document"]
        self.assertEqual(self.send(status, "get", user=self.b).status_code, 404)
        self.assertEqual(saved["id"], self.doc_id)
        self.assertEqual(saved["filename"], "交班.md")
        self.assertEqual(saved["created_at"], self.doc["created_at"])
        self.assertTrue(self.detail()["document"]["index_compatible"])
        self.assertNotIn("semantic_rebuild", self.detail())
        self.assertEqual(self.upgrade().status_code, 409)
        self.assertEqual(self.preflight()["document"]["id"], self.doc_id)
        self.assertEqual(self.preflight(self.b), {"status": "missing"})
        self.assertEqual(self.send("", files={"file": ("other.txt", self.raw)}).json(), saved)
        with patch.dict(os.environ, EMBEDDING_REVISION=""):
            self.assertEqual(self.preflight(), {"status": "missing"})
            self.assertFalse(self.detail()["document"]["index_compatible"])
        for old, new in zip(self.before, db.get_all_chunks(self.a), strict=True):
            for key in ("id", "content", "chunk_index", "doc_id"):
                self.assertEqual(old[key], new[key])
            self.assertNotEqual(old["embedding"], new["embedding"])
            self.assertEqual(len(new["embedding"]), 12)
        self.assertEqual(bookmark_store.locate(self.a, self.doc_id, 1), {**saved_note, "filename": "交班.md"})
        self.assertEqual(document_groups.get_group(self.a, group["id"])["documents"],
                         [{"id": self.doc_id, "filename": "交班.md"}])
        self.assertEqual(db.get_messages(session, user_id=self.a), messages)
        self.embed.assert_awaited_once()

    def test_preflight_survives_keyword_upgrade_and_multiple_model_changes(self):
        db.delete_document(self.doc_id, self.a)
        self.doc_id = self.send("/keyword", files={"file": ("a.md", self.raw)}).json()["id"]
        self.route = "/" + self.doc_id + "/semantic"
        plan = self.detail()["semantic_upgrade"]
        self.confirm = {"plan_id": plan["plan_id"], "confirmed": True}
        self.assertEqual(self.upgrade().status_code, 200)
        for model in ("second-name", "third-name", "example"):
            os.environ["EMBEDDING_MODEL"] = model
            plan = self.detail()["semantic_rebuild"]
            self.confirm = {"plan_id": plan["plan_id"], "confirmed": True, "replace_existing": True}
            self.assertEqual(self.upgrade().status_code, 200)
            self.assertEqual(self.preflight()["document"]["id"], self.doc_id)
            self.assertEqual(self.detail()["document"]["embedding_model"], model)
        self.assertEqual(self.embed.await_count, 4)
        self.assertEqual(len(db.list_documents(self.a)), 1)

    def test_replacement_rolls_back_invalid_vectors_provider_errors_and_midflight_configuration(self):
        async def change_config(texts):
            os.environ["EMBEDDING_REVISION"] = "different"
            return await self.new_vectors(texts)

        self.embed.side_effect = RuntimeError("private provider message")
        response = self.upgrade()
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("private", response.text)
        self.assert_intact()
        self.embed.side_effect = None
        self.embed.return_value = ([[0., 0.]] * len(self.before), "example")
        self.assertEqual(self.upgrade().status_code, 502)
        self.assert_intact()
        self.embed.side_effect = change_config
        with patch.dict(os.environ):
            self.assertEqual(self.upgrade().status_code, 409)
        self.assert_intact()

    def test_legacy_document_without_source_gets_digest_only_after_server_reprocesses(self):
        with db.get_conn() as conn:
            conn.execute("DELETE FROM document_uploads WHERE user_id = ? AND doc_id = ?", (self.a, self.doc_id))
            conn.execute("UPDATE documents SET embedding_space = NULL WHERE user_id = ? AND id = ?",
                         (self.a, self.doc_id))
        self.assertTrue(self.detail()["semantic_rebuild"]["replace_existing"])
        self.assertEqual(self.upgrade().status_code, 200)
        self.assertEqual(self.preflight(), {"status": "missing"})
        found = self.send("", files={"file": ("found.txt", self.raw)}).json()
        self.assertTrue(found["reused"])
        self.assertEqual(self.preflight()["document"]["id"], self.doc_id)
        self.embed.assert_awaited_once()

    def test_existing_target_prevents_overwrite_and_rebilling(self):
        found = self.send("", files={"file": ("another.md", self.raw)}).json()
        self.assertNotEqual(found["id"], self.doc_id)
        self.assertEqual(self.upgrade().status_code, 409)
        self.assertEqual(len(db.list_documents(self.a)), 2)
        self.assertEqual(self.preflight()["document"]["id"], found["id"])
        self.assertFalse(self.detail()["document"]["index_compatible"])
        self.embed.assert_awaited_once()

    def test_parallel_rebuilds_share_one_job_and_guard_revision_before_charge(self):
        async def run():
            ready, finish = asyncio.Event(), asyncio.Event()

            async def slow(texts):
                ready.set()
                await asyncio.wait_for(finish.wait(), 5)
                return await self.new_vectors(texts)

            self.embed.side_effect = slow
            args = (self.a, self.doc_id, self.plan["plan_id"])
            task = asyncio.create_task(rag.upgrade_document(*args, replace_existing=True))
            await asyncio.wait_for(ready.wait(), 3)
            try:
                pending = self.preflight()
                self.assertEqual(pending["status"], "pending")
                self.assertEqual(self.before, db.get_all_chunks(self.a))
                with self.assertRaises(rag.UploadBusy) as busy:
                    await rag.upgrade_document(*args, replace_existing=True)
                self.assertEqual(busy.exception.upload_id, pending["upload_id"])
                with patch.dict(os.environ, EMBEDDING_REVISION="v3"):
                    plan = self.detail()["semantic_rebuild"]
                    args3 = (self.a, self.doc_id, plan["plan_id"])
                    _, _, earlier = semantic_index.prepare(
                        *args3, *rag.get_embedding_config()[1:], rag.EMBED_BATCH_SIZE, replace_existing=True)
                    with self.assertRaises(upload_index.IndexConflict):
                        await rag.upgrade_document(*args3, replace_existing=True)
            finally:
                finish.set()
                await task
            with db.get_conn() as conn, self.assertRaises(upload_index.IndexConflict):
                earlier.claim(conn)
            with patch.dict(os.environ, EMBEDDING_REVISION="v3"):
                with self.assertRaises(upload_index.IndexConflict):
                    await rag.upgrade_document(*args3, replace_existing=True)
            self.embed.assert_awaited_once()
        asyncio.run(run())
