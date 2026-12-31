"""Word 正文、表格和不应进入检索的内容，以及预检、复用与多用户边界。"""

import hashlib
from io import BytesIO
import unittest
from unittest.mock import patch
from zipfile import ZIP_BZIP2, ZIP_STORED, ZipFile

from tests.container.word_fixture import docx, paragraph, table
from tests.semantic_fixtures import SemanticCase
import db
import document_store
import rag
import word_text


def handbook():
    return (paragraph("交接说明 🖋") + table([["项目", "编号", "负责人"], ["阀门", "S-117", "值班员"]])
            + paragraph("核对铭牌和接班单。"))


class WordTextTests(unittest.TestCase):
    def test_standard_and_strict_wordprocessing_with_tables_crlf_and_split_runs(self):
        body = """
            <w:p><w:r><w:t>甲</w:t><w:tab/><w:t>乙 &amp; 丙</w:t></w:r>
            <w:hyperlink><w:r><w:t> 查看详情</w:t><w:br/><w:t>下一行</w:t></w:r></w:hyperlink></w:p>
            <w:p><w:r><w:rPr><w:vanish w:val="false"/></w:rPr><w:t>保留</w:t><w:cr/><w:t>核对</w:t></w:r></w:p>
            <w:tbl><w:tr>
              <w:tc><w:p><w:r><w:t>多行</w:t></w:r></w:p><w:p><w:r><w:t>单元格</w:t></w:r></w:p></w:tc>
              <w:tc><w:p/></w:tc><w:tc><w:p><w:r><w:t>末列</w:t></w:r></w:p></w:tc>
            </w:tr></w:tbl>
        """
        expected = "甲\t乙 & 丙 查看详情\n下一行\n\n保留\n核对\n\n多行\n单元格 |  | 末列"
        for opts in ({}, {"compression": ZIP_STORED}, {"encoding": "utf-16"},
                     {"ns": "http://purl.oclc.org/ooxml/wordprocessingml/main"}):
            raw = docx(body, **opts)
            text, fmt, chunks, origin = rag.parse_file("大纲.DoCx", raw)
            self.assertEqual((text, fmt), (expected, "DOCX"))
            self.assertEqual(chunks, rag.split_text(expected))
            self.assertIsNone(origin)

    def test_unknown_elements_hidden_text_and_metadata_are_not_indexed_or_loaded(self):
        hidden = paragraph("private-only")
        body = f"""
            <w:del>{hidden}</w:del><w:moveFrom>{hidden}</w:moveFrom>
            <w:sdt><w:sdtPr>{hidden}</w:sdtPr><w:sdtContent>{paragraph("要点")}</w:sdtContent></w:sdt>
            <w:p><w:r><w:instrText>private field</w:instrText><w:t>结果</w:t></w:r>
              <w:r><w:rPr><w:vanish/></w:rPr><w:t>private</w:t></w:r>
              <w:r><w:rPr><w:webHidden/></w:rPr><w:t>private</w:t></w:r>
              <w:r><w:delText>private</w:delText><w:drawing>{hidden}</w:drawing></w:r>
              <w:ins><w:r><w:t>已更新</w:t></w:r></w:ins>
              <w:r><w:t>手册</w:t><w:noBreakHyphen/><w:t>1</w:t></w:r>
            </w:p>
            <custom xmlns="urn:private">{hidden}</custom>
        """
        raw = docx(body, extra={"word/header1.xml": hidden, "docProps/core.xml": "private",
                                "word/comments.xml": hidden, "word/media/image1.png": b"private",
                                "word/_rels/document.xml.rels": 'TargetMode="External"'})
        opened = []
        original = ZipFile.open

        def record(archive, part, *args, **kwargs):
            opened.append(part.filename)
            return original(archive, part, *args, **kwargs)

        with patch.object(ZipFile, "open", record), patch("socket.getaddrinfo") as dns:
            text = rag.extract_text("note.docx", raw)
        dns.assert_not_called()
        self.assertEqual(opened, ["[Content_Types].xml", "word/document.xml"])
        self.assertEqual(text, "要点\n\n结果已更新手册‑1")

    def test_deleted_rows_and_cells_are_skipped_without_removing_surviving_table_text(self):
        body = f"""
            <w:tbl>
              <w:tr><w:trPr><w:del w:id="1"/></w:trPr><w:tc>{paragraph('删去整行')}</w:tc></w:tr>
              <w:tr>
                <w:trPr><w:trPrChange><w:trPr><w:del/></w:trPr></w:trPrChange></w:trPr>
                <w:tc>{paragraph('当前设备')}</w:tc>
                <w:tc><w:tcPr><w:cellDel w:id="2"/></w:tcPr>{paragraph('已废止')}</w:tc>
                <w:tc>{paragraph('已核实')}</w:tc>
              </w:tr>
            </w:tbl>
        """
        self.assertEqual(rag.extract_text("book.docx", docx(body)), "当前设备 | 已核实")

    def test_streamed_xml_and_nested_table_preserve_order_and_spaces(self):
        text = ("字 𠮷✨" * 21_000) + "末尾"
        nested = "<w:tbl><w:tr><w:tc>" + paragraph("首项") + table([["A", "B"]]) + "</w:tc></w:tr></w:tbl>"
        payload = docx(paragraph(text) + nested + paragraph("末项"))
        self.assertEqual(rag.extract_text("large.docx", payload), text + "\n\n首项\nA | B\n\n末项")

    def test_limits_apply_before_indexing_and_are_never_silent_truncation(self):
        raw = docx(handbook())
        for key, limit in (("MAX_PARTS", 2), ("MAX_XML_BYTES", 100), ("MAX_DEPTH", 4),
                           ("MAX_CHARS", 8), ("MAX_ELEMENTS", 7)):
            with self.subTest(key=key), patch.object(word_text, key, limit):
                with self.assertRaisesRegex(rag.DocumentError, "拆分"):
                    rag.parse_file("文档.docx", raw)
        with patch.object(word_text, "MAX_CHARS", 5), self.assertRaisesRegex(rag.DocumentError, "拆分"):
            rag.extract_text("table.docx", docx(table([["1", "2", "3"]])))

    def test_unsupported_parts_and_document_types_fail_safely(self):
        raw = docx(handbook())
        empty = BytesIO()
        with ZipFile(empty, "w") as archive:
            archive.writestr("private-path", "private")
        variants = [
            b"private", raw[:170], empty.getvalue(), b"\xd0\xcf\x11\xe0private",
            docx("<w:p>private"), docx(paragraph("private"), ns="urn:private"),
            docx("", extra={"word/footer.xml": paragraph("private")}),
            docx(handbook(), extra={"word/Document.xml": "private"}),
            docx(handbook(), extra={"word/vbaProject.bin": "private"}),
            docx(handbook(), media="application/vnd.ms-word.document.macroEnabled.main+xml"),
            docx(handbook(), before="<!DOCTYPE private>"),
            docx(handbook(), before="<!DOCTYPE private>", encoding="utf-16"),
            docx(handbook(), compression=ZIP_BZIP2),
        ]
        for i, value in enumerate(variants):
            with self.subTest(case=i), self.assertRaises(rag.DocumentError) as error:
                rag.extract_text("private.docx", value)
            self.assertNotIn("private", str(error.exception))


class WordApiTests(SemanticCase):
    def setUp(self):
        super().setUp()
        self.book = docx(handbook(), extra={"word/header1.xml": "private-header"})
        self.plain = "交接说明 🖋\n\n项目 | 编号 | 负责人\n\n阀门 | S-117 | 值班员\n\n核对铭牌和接班单。"

    def submit(self, path="/keyword", *, name="设备流程.DOCX", raw=None, status=200, **opts):
        response = self.send(path, files={"file": (name, self.book if raw is None else raw)}, **opts)
        self.assertEqual(response.status_code, status, response.content[:128])
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private", response.text)
        return response.json()

    def probe(self, raw=None, kind="docx", hybrid=False, **opts):
        raw = self.book if raw is None else raw
        body = {"kind": kind, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        return self.send("/preflight" if hybrid else "/keyword/preflight", json=body, **opts).json()

    def test_inspect_confirm_filter_search_rename_and_owner(self):
        self.assertTrue(self.client.get("/api/health").json()["docx_import"])
        info = self.submit("/import/inspect")
        self.assertEqual((info["format"], info["chunk_count"]), ("DOCX", 1))
        self.assertEqual(info["samples"], [{"content": self.plain, "chunk_index": 1}])
        self.assertEqual(self.probe(), {"status": "missing"})
        fields = {"mode": "keyword", "plan_id": info["options"]["keyword"]["plan_id"], "confirmed": "true"}
        self.submit("/import/confirm", data=fields, user=self.b, status=409)
        self.submit("/import/confirm", data=fields, raw=docx(handbook()), status=409)
        doc = self.submit("/import/confirm", data=fields)
        self.assertEqual(doc["index_mode"], "keyword")
        self.assertEqual(self.probe()["document"]["id"], doc["id"])
        self.assertEqual(self.probe(kind="text"), {"status": "missing"})
        self.assertEqual(self.probe(user=self.b), {"status": "missing"})
        filters = {"query": "s-117", "file_type": "docx", "index_mode": "keyword", "search_in": "content"}
        hits = self.send("/page", json=filters).json()["documents"]
        self.assertEqual([r["id"] for r in hits], [doc["id"]])
        self.assertEqual(self.send("/page", json=filters, user=self.b).json()["documents"], [])
        self.assertIn("阀门 | S-117", hits[0]["excerpt"])
        self.assertNotIn("pdf_pages", hits[0])
        document_store.rename_document(self.a, doc["id"], "新流程.docx")
        self.assertEqual(self.probe()["document"]["filename"], "新流程.docx")
        self.assertEqual(self.submit(name="不同.docx")["id"], doc["id"])
        self.embed.assert_not_awaited()

    def test_same_visible_chunks_share_only_in_same_mode_user_and_vector_space(self):
        vector = self.submit("")
        self.assertEqual(self.embed.await_args.args[0], [self.plain])
        self.assertEqual(self.probe(hybrid=True)["document"]["id"], vector["id"])
        self.assertEqual(self.probe(), {"status": "missing"})
        self.assertTrue(self.submit("", name="另一版.docx", raw=docx(handbook()))["reused"])
        self.assertEqual(self.submit("", name="另一份.md", raw=self.plain.encode())["id"], vector["id"])
        self.assertEqual(self.embed.await_count, 1)
        keyword = self.submit(name="原纯文本.txt", raw=self.plain.encode())
        self.assertNotEqual(vector["id"], keyword["id"])
        self.assertEqual(self.submit()["id"], keyword["id"])
        self.assertEqual(self.probe()["document"]["id"], keyword["id"])
        alt = self.submit("", user=self.b)
        self.assertNotEqual(alt["id"], vector["id"])
        self.assertEqual(self.embed.await_count, 2)
        self.assertTrue(db.delete_document(vector["id"], self.a))
        self.assertEqual(self.probe(hybrid=True), {"status": "missing"})
        self.assertEqual(self.probe(hybrid=True, user=self.b)["document"]["id"], alt["id"])
        self.assertEqual(self.probe()["document"]["id"], keyword["id"])

    def test_invalid_file_never_sends_to_embeddings_or_creates_a_lease(self):
        before = db.list_documents(self.a)
        for name, raw in [("legacy.doc", self.book), ("bad.docm", self.book), ("bad.docx", b"private"),
                          ("empty.docx", docx("")), ("file.docx", docx("private", before="<!DOCTYPE private>"))]:
            for endpoint in ("/keyword", "", "/import/inspect"):
                self.submit(endpoint, name=name, raw=raw, status=400)
        self.assertEqual(before, db.list_documents(self.a))
        with db.get_conn() as conn:
            self.assertFalse(conn.execute("SELECT 1 FROM document_uploads WHERE user_id = ? AND doc_id IS NULL",
                                          (self.a,)).fetchone())
        self.embed.assert_not_awaited()
