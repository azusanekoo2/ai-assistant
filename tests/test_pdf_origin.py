"""真实 PDF、空白页、重叠、重复上传和精确来源。测试不需要外部模型。"""

import asyncio
from dataclasses import replace
import json
import os
import random
import sqlite3
import unittest
from unittest.mock import patch

from tests.container.pdf_fixture import pdf
from tests.test_document_focus import FocusFixture
from tests.semantic_fixtures import SemanticCase
import agent
import auth
import bookmark_store
import chunking
import db
import document_comparison
import document_store
import pdf_origin
import rag
import upload_index


def example():
    return pdf("A" * 440, "", "B" * 120, "C" * 320, "", "D" * 190, "E" * 640)


class PdfOriginTests(SemanticCase):
    def setUp(self):
        super().setUp()
        self.raw = example()
        self.item = self.upload(self.raw)
        self.pdf_id = self.item["id"]
        self.root = "/" + self.pdf_id

    def upload(self, raw, *, name="接班.PDF", user=None, hybrid=False):
        res = self.send("" if hybrid else "/keyword", user=user, files={"file": (name, raw)})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def chunks(self, doc=None, user=None):
        return self.send("/" + (doc or self.pdf_id) + "/chunks?size=20", "get", user=user).json()

    def locate(self, n, status=200, user=None, key=None):
        url = "/" + (key or self.pdf_id) + f"/pdf-pages/{n}"
        res = self.send(url, "get", user=user)
        self.assertEqual(res.status_code, status, res.text)
        self.assertEqual(res.headers["cache-control"], "no-store")
        return res.json()

    def test_real_pdf_marker_coverage_blank_pages_and_lookup_both_directions(self):
        result = self.chunks()
        self.assertEqual(result["document"]["pdf_page_count"], 7)
        self.assertEqual([r["pdf_pages"] for r in result["chunks"]], [[1], [1, 3], [3, 4], [4, 6], [7], [7]])
        expected = [(1, 2), (None, None), (2, 3), (3, 4), (None, None), (4, 4), (5, 6)]
        for n, (a, b) in enumerate(expected, 1):
            self.assertEqual(self.locate(n), {"first_chunk": a, "last_chunk": b, "page": n, "page_count": 7})
        for n in (0, -1, 8):
            self.locate(n, 400)
        self.locate("not-a-page", 422)
        self.assertEqual(self.locate(1, 404, self.b), self.locate(1, 404, key="missing"))
        self.assertEqual(self.locate(100, 404, self.b), self.locate(100, 404, key=self.doc_id))
        self.assertEqual(self.client.get("/api/documents" + self.root + "/pdf-pages/1").status_code, 401)
        self.assertNotIn("pdf_page_count", self.chunks(self.doc_id)["document"])
        self.assertNotIn("pdf_pages", self.chunks(self.doc_id)["chunks"][0])
        self.embed.assert_not_awaited()

    def test_samples_use_selected_file_but_reuse_retains_first_file_pages(self):
        variant = pdf("", "A" * 440, "B" * 120, "C" * 320, "D" * 190, "", "E" * 640, "")
        self.assertEqual(rag.extract_text("one.pdf", variant), rag.extract_text("two.pdf", self.raw))
        preview = self.send("/import/inspect", files={"file": ("later.pdf", variant)}).json()
        self.assertEqual(preview["pdf_page_count"], 8)
        self.assertEqual(preview["samples"][0]["pdf_pages"], [2])
        self.assertEqual(preview["options"]["keyword"]["id"], self.pdf_id)
        self.assertTrue(self.upload(variant, name="later.pdf")["reused"])
        self.assertEqual(self.chunks()["chunks"][0]["pdf_pages"], [1])
        alternate = self.upload(variant, user=self.b)
        self.assertNotEqual(alternate["id"], self.pdf_id)
        self.assertEqual(self.chunks(alternate["id"], self.b)["chunks"][0]["pdf_pages"], [2])
        self.assertEqual(self.chunks(alternate["id"], self.b)["document"]["pdf_page_count"], 8)
        self.embed.assert_not_awaited()

    def test_keyword_upgrade_rebuild_background_upload_and_rename_keep_provenance(self):
        before = self.chunks()
        for revision, action in (("", "semantic_upgrade"), ("next", "semantic_rebuild")):
            with patch.dict(os.environ, EMBEDDING_REVISION=revision):
                plan = self.chunks()[action]
                res = self.send(self.root + "/semantic", background=True, json={
                    "confirmed": True, "plan_id": plan["plan_id"], "replace_existing": bool(revision),
                })
                self.assertEqual(res.status_code, 202)
                self.assertEqual(self.chunks()["chunks"], before["chunks"])
                self.assertEqual(self.locate(3)["first_chunk"], 2)
        document_store.rename_document(self.a, self.pdf_id, "仍有页号.pdf")
        db.init_db()
        self.assertEqual(self.chunks()["chunks"], before["chunks"])
        self.assertEqual(self.chunks()["document"]["filename"], "仍有页号.pdf")
        response = self.send("", files={"file": ("async.pdf", pdf("accounting", "", "deadline"))}, background=True)
        self.assertEqual(response.status_code, 202)
        completed = self.send("/uploads/" + response.json()["upload_id"], "get").json()["document"]
        self.assertEqual(self.chunks(completed["id"])["chunks"][0]["pdf_pages"], [1, 3])
        self.assertEqual(self.embed.await_count, 3)

    def test_atomic_publish_rejects_inconsistent_locations_and_foreign_chunk_ids(self):
        raw = pdf("payment")
        pieces, task = rag._prepare_upload(self.a, "bad.pdf", raw, True)
        for pages in ([], [(1, 2)], [()], [(0,)], [(1, 1)], [(1,), (1,)]):
            bad = replace(task, origin=pdf_origin.Origin(1, pages))
            with db.get_conn() as conn:
                bad.claim(conn)
            with self.assertRaises(ValueError):
                db.create_document_with_chunks(self.a, "bad.pdf", len(raw), "", pieces, None, upload=bad)
            with db.get_conn() as conn:
                bad.release(conn)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM pdf_documents").fetchone()[0], 1)
            self.assertEqual(len(db.list_documents(self.a)), 2)
        original = db.get_all_chunks(self.a)
        text_id = next(row["id"] for row in original if row["doc_id"] == self.doc_id)
        with db.get_conn() as conn, self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO pdf_chunk_pages VALUES(?,?,?,?)", (self.a, self.pdf_id, text_id, 1))
        with db.get_conn() as conn, self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO pdf_documents VALUES(?,?,?)", (self.b, self.pdf_id, 20))
        db.delete_document(self.pdf_id, self.a)
        self.locate(1, 404)
        with db.get_conn() as conn:
            self.assertFalse(conn.execute("SELECT 1 FROM pdf_chunk_pages").fetchall())
            self.assertFalse(conn.execute("SELECT 1 FROM pdf_documents").fetchall())
            self.assertFalse(conn.execute("PRAGMA foreign_key_check").fetchall())
        self.embed.assert_not_awaited()

    def test_literal_retrieval_agent_bookmark_and_comparison_agree_on_original_pages(self):
        doc = self.upload(pdf("record W4037", "", "check light"), name="origin.pdf")
        doc_id = doc["id"]
        note = bookmark_store.create(self.a, doc_id, 1, "internal-note")
        updated = bookmark_store.update(self.a, note["id"], 1, "new-note")
        hits = self.send("/retrieve", json={"query": "W4037", "document_ids": [doc_id]}).json()["hits"]
        formatted, agent_hits = asyncio.run(agent.execute_agent_tool(
            self.a, "search_documents", '{"query":"W4037"}', document_ids=[doc_id],
        ))
        diff = document_comparison.compare(self.a, doc_id, self.pdf_id)
        for record in (note, updated, bookmark_store.locate(self.a, doc_id, 1),
                       bookmark_store.search(self.a)["bookmarks"][0], hits[0], agent_hits[0],
                       document_store.search_documents(self.a, "W4037")["documents"][0],
                       self.send("/page", json={"query": "W4037"}).json()["documents"][0],
                       diff["rows"][0]["left"]):
            self.assertEqual(record["pdf_pages"], [1, 3])
        self.assertEqual(diff["rows"][0]["right"]["pdf_pages"], [1])
        self.assertNotIn("new-note", str([hits, formatted, agent_hits, diff]))
        self.assertIn("PDF 第 1、3 页", formatted)
        self.embed.assert_not_awaited()

    def test_legacy_and_text_duplicates_never_acquire_a_false_pdf_page_number(self):
        sample = pdf("same bytes of text")
        text = self.upload(b"same bytes of text", name="source.md")
        match = self.upload(sample)
        self.assertEqual(text["id"], match["id"])
        self.locate(1, 404, key=text["id"])
        self.assertNotIn("pdf_pages", self.chunks(text["id"])["chunks"][0])
        with db.get_conn() as conn:
            conn.execute("DELETE FROM pdf_documents WHERE user_id=? AND doc_id=?", (self.a, self.pdf_id))
        self.locate(1, 404)
        self.assertNotIn("pdf_page_count", self.chunks()["document"])
        self.assertEqual(self.upload(self.raw)["id"], self.pdf_id)
        self.assertNotIn("pdf_pages", self.chunks()["chunks"][0])
        self.embed.assert_not_awaited()


class PdfChatTests(FocusFixture):
    def test_exact_citations_retain_page_numbers_after_deletion_in_history_and_opt_in_exports(self):
        doc = self.client.post("/api/documents/keyword", headers=self.headers,
                               files={"file": ("guide.pdf", example())}).json()
        doc_id = doc["id"]
        bookmark_store.create(self.uid, doc_id, 2, "personal-secret")
        spec = {"mode": "passages", "passages": [{"doc_id": doc_id, "chunk_index": i} for i in (2, 6)]}
        preview = self.client.post("/api/documents/passages/preview", headers=self.headers, json={
            "document_ids": [doc_id], "document_focus": spec,
        }).json()
        self.assertEqual([r["pdf_pages"] for r in preview["sources"]], [[1, 3], [7]])
        events = self.ask([doc_id], spec)
        self.assertEqual(events[1]["sources"], preview["sources"])
        sent = json.loads(self.fake.requests[-1]["messages"][-1]["content"])
        self.assertEqual([r["pdf_pages"] for r in sent["excerpts"]], [[1, 3], [7]])
        self.assertNotIn("personal-secret", str(self.fake.requests))
        self.assertNotIn(doc_id, str(sent))
        sid = events[0]["session"]["id"]
        self.assertTrue(db.delete_document(doc_id, self.uid, bookmark_revision=1))
        self.assertEqual(db.get_messages(sid, user_id=self.uid)[1]["sources"], events[1]["sources"])
        endpoint = f"/api/sessions/{sid}/export"
        plain = self.client.get(endpoint, headers=self.headers, params={"format": "txt"})
        self.assertNotIn("PDF 第", plain.text)
        for fmt in ("json", "txt"):
            response = self.client.get(endpoint, headers=self.headers, params={"format": fmt, "include_sources": True})
            self.assertEqual(response.status_code, 200, response.text[:120])
            self.assertNotIn("personal-secret", response.text)
            self.assertNotIn(doc_id, response.text)
            if fmt == "json":
                self.assertEqual(response.json()["messages"][1]["sources"][0]["pdf_pages"], [1, 3])
            else:
                self.assertIn("PDF 第 1、3 页", response.text)
                self.assertIn("PDF 第 7 页", response.text)
        other = {"Authorization": "Bearer " + auth.create_access_token(self.other, "other")}
        self.assertEqual(self.client.get(endpoint, headers=other, params={"format": "json"}).status_code, 404)


class PdfChunkTests(unittest.TestCase):
    def test_page_coverage_matches_every_character_even_when_overlap_spans_multiple_pages(self):
        rng = random.Random(227)
        for _ in range(240):
            pages = [(k, (chr(65 + k) * rng.randint(1, 110) + rng.choice(["\r\n", " ", "\n\n", "\t"])) *
                      rng.randint(1, 4)) for k in range(1, 16) if rng.random() > 0.25]
            pages = [(k, text.strip()) for k, text in pages]
            text = "\n\n".join(content for _, content in pages)
            size = rng.choice([18, 33, 73, 128, 500])
            overlap = rng.randint(0, size - 1)
            plain = rag.split_text(text, size, overlap)
            chunks, labels = chunking.split_pages(pages, size, overlap)
            self.assertEqual(chunks, plain)
            self.assertEqual(upload_index.content_fingerprint(chunks), upload_index.content_fingerprint(plain))
            for chunk, actual in zip(chunks, labels, strict=True):
                expected = tuple(sorted(set(ord(c) - 65 for c in chunk if c.isalpha())))
                self.assertEqual(actual, expected)

    def test_compact_label_does_not_invent_missing_page_numbers(self):
        self.assertEqual(pdf_origin.page_label([1]), "PDF 第 1 页")
        self.assertEqual(pdf_origin.page_label([1, 3, 4, 5, 8, 10, 11]), "PDF 第 1、3–5、8、10–11 页")
        for invalid in ([], None, False, "1", [0], [True], [3, 2], [2, 2], [1, {}]):
            self.assertEqual(pdf_origin.page_label(invalid), "")
