"""导出跨页筛选后的收藏。逐一核对权限、版本、临时文件和自选字段。"""

import asyncio
import json
from unittest.mock import patch

from starlette.requests import ClientDisconnect

from tests.container.pdf_fixture import pdf
from tests.semantic_fixtures import SemanticCase
import auth
import bookmark_export
import bookmark_store
import db
import document_store
import private_download


class ExportTests(SemanticCase):
    root = "/api/bookmarks/export"

    def setUp(self):
        super().setUp()
        self.other = db.create_document_with_chunks(self.b, "别人的.md", 1, "", ["他的正文"], [[1.0]])["id"]
        self.secret = bookmark_store.create(self.b, self.other, 1, "别人的同名备注")
        self.main = bookmark_store.create(self.a, self.doc_id, 1, "跟进 🖋\n税率 8%_AB同名备注")
        self.second = bookmark_store.create(self.a, self.doc_id, 2)
        self.pdf_id = self.send("/keyword", files={"file": ("指南.pdf", pdf("Opening", "", "Duties"))}).json()["id"]
        self.pdf = bookmark_store.create(self.a, self.pdf_id, 1, "文件查对")
        self.notes = [self.pdf, self.second, self.main]

    def api(self, body, *, preview=False, user=None, status=200):
        headers = {}
        if user != "":
            headers["Authorization"] = "Bearer " + auth.create_access_token(user or self.a, "owner")
        result = self.client.post(self.root + ("/preview" if preview else ""), json=body, headers=headers)
        self.assertEqual(result.status_code, status, result.content[:100])
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(result.headers["x-content-type-options"], "nosniff")
        for key in (self.a, self.b, self.other, self.doc_id, self.main["id"], self.pdf_id,
                    self.secret["id"], "别人的", "他的正文", "leaked-input"):
            self.assertNotIn(key, result.text)
        if not preview and status == 200:
            ext = body["format"]
            self.assertEqual(int(result.headers["content-length"]), len(result.content))
            self.assertEqual(result.headers["content-disposition"], f'attachment; filename="bookmarks.{ext}"')
            self.assertIn("sandbox", result.headers["content-security-policy"])
            self.assertEqual(result.headers["content-type"].split(";")[0],
                             "text/plain" if ext == "txt" else "application/json")
            self.assertNotIn(body["plan_id"], result.text)
        else:
            self.assertNotIn("Content-Disposition", result.headers)
        self.embed.assert_not_awaited()
        return result

    def export_plan(self, **filters):
        info = self.api(filters, preview=True).json()
        self.assertEqual(set(info), {"total", "document_count", "note_count", "plan_id"})
        self.assertRegex(info["plan_id"], "^[0-9a-f]{64}$")
        return {**filters, "format": "json", "confirmed": True, "plan_id": info["plan_id"]}

    def test_default_contains_only_locations_and_dates(self):
        self.assertTrue(self.client.get("/api/health").json()["bookmark_export"])
        preview = self.api({}, preview=True).json()
        self.assertEqual((preview["total"], preview["note_count"], preview["document_count"]), (3, 2, 2))
        for value in ("指南", "跟进", "Opening", "original"):
            self.assertNotIn(value, str(preview))
        result = self.api(self.export_plan()).json()
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["summary"], {"total": 3, "document_count": 2,
                                              "include_notes": False, "include_content": False})
        self.assertEqual([x["document_number"] for x in result["bookmarks"]], [1, 2, 2])
        for actual, item in zip(result["bookmarks"], self.notes, strict=True):
            self.assertEqual({k: v for k, v in actual.items() if k != "document_number"},
                             {k: item[k] for k in ("filename", "chunk_index", "created_at", "updated_at", "pdf_pages")
                              if k in item})
        txt = self.api(dict(self.export_plan(), format="txt")).text
        self.assertIn("指南.pdf · 片段 1 · PDF 第 1、3 页", txt)
        for field in ("备注", "跟进", "值班手册", "Opening", "文件查对"):
            self.assertNotIn(field, txt)

    def test_text_and_json_use_separate_opt_ins_without_exposing_filter_text(self):
        body = self.export_plan(query="%_ab", document_ids=[self.doc_id, self.pdf_id], only_notes=True)
        for content in (False, True):
            for notes in (False, True):
                req = dict(body, include_content=content, include_notes=notes)
                result = self.api(req).json()
                self.assertEqual(result["summary"]["total"], 1)
                record, = result["bookmarks"]
                self.assertEqual(record.get("note"), self.main["note"] if notes else None)
                self.assertEqual(record.get("content"), self.main["content"] if content else None)
                txt = self.api(dict(req, format="txt")).text
                self.assertNotIn("%_ab", txt + str(result))
                self.assertEqual("跟进" in txt, notes)
                self.assertEqual("值班手册" in txt, content)
                self.assertNotIn("指南", txt)

    def test_exports_all_pages_with_stable_ties_and_different_sources_of_same_name(self):
        docs = []
        for j in range(2):
            key = db.create_document_with_chunks(self.a, "同名.md", 8, "", [f"正文{j}-{i}" for i in range(75)],
                                                [[1.0]] * 75)["id"]
            docs.append(key)
            with db.get_conn() as conn:
                conn.execute(
                    """INSERT INTO document_bookmarks(user_id,id,doc_id,chunk_id,note,created_at,updated_at)
                       SELECT d.user_id, 'test'||c.id,d.id,c.id,'笔记'||c.id,'2099','2099' FROM doc_chunks c
                       JOIN documents d ON c.doc_id = d.id WHERE d.user_id=? AND d.id=?""", (self.a, key),
                )
        req = self.export_plan(query="正文", document_ids=docs, only_notes=True)
        result = self.api(dict(req, include_notes=True, include_content=True)).json()
        items = result["bookmarks"]
        self.assertEqual(len(items), 150)
        self.assertEqual({r["document_number"] for r in items}, {1, 2})
        for num in (1, 2):
            subset = [r for r in items if r["document_number"] == num]
            self.assertEqual(len({r["content"].split("-")[0] for r in subset}), 1)
            self.assertEqual({r["chunk_index"] for r in subset}, set(range(1, 76)))
        pages = [bookmark_store.search(self.a, document_ids=docs, query="正文", only_notes=True, offset=n, limit=30)
                 for n in range(0, 150, 30)]
        self.assertEqual([r["note"] for r in items], [r["note"] for p in pages for r in p["bookmarks"]])

    def test_auth_owner_and_filters_cannot_be_replaced(self):
        req = self.export_plan()
        self.api(req, user="", status=401)
        self.api({}, user="", preview=True, status=401)
        self.api(req, user=self.b, status=409)
        for documents in ([self.doc_id, self.other], ["not-available"]):
            self.api(dict(req, document_ids=documents), status=404)
            self.api({"document_ids": documents}, preview=True, status=404)
        # 即使恰好选中相同结果，也不能把限定导出悄悄改成全库导出。
        self.api(dict(req, document_ids=[self.doc_id, self.pdf_id]), status=409)
        self.api(dict(req, only_notes=True), status=409)
        self.api(dict(req, query="跟进"), status=409)
        self.api(dict(req, plan_id="1" * 64), status=409)
        empty = self.api({"query": "别人的"}, preview=True).json()
        self.assertEqual(empty, {"plan_id": None, "total": 0, "document_count": 0, "note_count": 0})
        self.api(dict(req, query="别人的"), status=409)

    def test_rejects_invalid_or_unconfirmed_export_and_never_echoes_extra_input(self):
        req = self.export_plan()
        self.api(dict(req, confirmed=False), status=400)
        self.api({k: v for k, v in req.items() if k != "confirmed"}, status=422)
        for patch_data in ({"include_notes": 1}, {"include_content": "true"}, {"confirmed": "yes"},
                           {"document_ids": []}, {"query": "leaked-input" * 12}, {"format": "leaked-input"},
                           {"plan_id": "leaked-input"}, {"user_id": self.a}, {"offset": 8},
                           {"limit": 2}, {"leaked-input": "raw"}):
            self.api({**req, **patch_data}, status=422)
        self.api({"include_notes": True}, preview=True, status=422)

    def test_renames_new_changed_deleted_or_recreated_bookmarks_block_stale_confirmation(self):
        req = self.export_plan()
        document_store.rename_document(self.a, self.doc_id, "改名.md")
        self.api(req, status=409)
        req = self.export_plan()
        version = bookmark_store.update(self.a, self.main["id"], 1, "另一窗口修改")
        self.api(req, status=409)
        req = self.export_plan()
        bookmark_store.delete(self.a, self.main["id"], version["revision"])
        self.api(req, status=409)
        bookmark_store.create(self.a, self.doc_id, 1, version["note"])
        self.api(req, status=409)
        req = self.export_plan()
        bookmark_store.create(self.a, self.doc_id, 3)
        self.api(req, status=409)
        req = self.export_plan(document_ids=[self.pdf_id])
        bookmark_store.update(self.a, self.second["id"], 1, "不相关的更新")
        self.assertEqual(len(self.api(req).json()["bookmarks"]), 1)
        db.delete_document(self.pdf_id, self.a, bookmark_revision=1)
        self.api(req, status=404)

    def test_single_snapshot_releases_wal_and_closes_after_disconnect(self):
        args = self.export_plan()
        args.pop("confirmed")
        records = bookmark_export._records
        def mutate(*fields):
            bookmark_store.update(self.a, self.main["id"], 1, "下一次下载才可见")
            yield from records(*fields)
        with patch.object(bookmark_export, "_records", side_effect=mutate), patch.object(private_download, "SPOOL_LIMIT", 64):
            response = bookmark_export.prepare(self.a, **args, include_notes=True)
        self.assertTrue(response._file._rolled)
        with db.get_conn() as conn:
            self.assertEqual(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
        data = json.load(response._file)
        self.assertEqual(data["bookmarks"][-1]["note"], self.main["note"])
        response._file.seek(0)

        async def interrupt(frame):
            if frame["type"] == "http.response.body":
                raise OSError("disconnected")

        with self.assertRaises(ClientDisconnect):
            asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, interrupt))
        self.assertTrue(response._file.closed)
        self.api(dict(args, confirmed=True), status=409)

    def test_mid_export_storage_error_discards_partial_result(self):
        request = self.export_plan()
        actual = private_download.SpooledTemporaryFile(mode="w+b")

        def failure(*_):
            yield "leaked-input"
            raise OSError("leaked-input")

        with patch.object(private_download, "SpooledTemporaryFile", return_value=actual), \
             patch.object(bookmark_export, "_json", side_effect=failure):
            self.api(request, status=503)
        self.assertTrue(actual.closed)
