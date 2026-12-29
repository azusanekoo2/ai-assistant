"""只把明确的输入错误返回给上传者，供应商与解析器异常不回显。"""

import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db
import rag


def pdf(*lines, locked=False):
    writer = PdfWriter()
    for line in lines:
        page = writer.add_blank_page(width=144, height=144)
        if not line:
            continue
        font = DictionaryObject({NameObject(k): NameObject(v) for k, v in (
            ("/Type", "/Font"), ("/Subtype", "/Type1"), ("/BaseFont", "/Helvetica"))})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F"): font})
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F 12 Tf 12 100 Td ({line}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
    if locked:
        writer.encrypt("fixture")
    dest = io.BytesIO()
    writer.write(dest)
    return dest.getvalue()


class FileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "test.db"),
                                     JWT_SECRET_KEY="a" * 48, EMBEDDING_API_KEY="offline",
                                     PYTHON_DOTENV_DISABLED="1"))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.uid = db.create_user("offline", "unused")["id"]
        self.auth = {"Authorization": f"Bearer {auth.create_access_token(self.uid, 'offline')}"}

    def send(self, raw, name="file.pdf"):
        return self.client.post("/api/documents", files={"file": (name, raw)}, headers=self.auth)

    def test_pdf_text_skips_empty_pages_and_obeys_extracted_limit(self):
        data = pdf("one", "", "two")
        self.assertEqual(rag.extract_text("doc.PDF", data), "one\n\ntwo")
        with patch.object(rag, "MAX_PDF_CHARS", 7):
            result = self.send(data)
        self.assertEqual(result.status_code, 400)
        self.assertIn("拆分", result.text)
        self.assertFalse(db.list_documents(self.uid))

    def test_invalid_input_is_400_and_does_not_start_embedding(self):
        examples = [
            ("a.md", b"", "为空"), ("a.txt", b" \n", "提取"),
            ("a.pdf", b"private-other-format", "格式"),
            ("a.pdf", pdf("private", locked=True), "密码"),
            ("a.pdf", pdf(""), "扫描"), ("a.bin", b"private", "格式"),
            ("a.pdf", b"%PDF-1.7\nprivate-data\n", "完整性"),
        ]
        with patch.object(rag, "embed_texts") as embed:
            for name, data, expected in examples:
                with self.subTest(expected=expected):
                    result = self.send(data, name)
                    self.assertEqual(result.status_code, 400)
                    self.assertIn(expected, result.text)
                    self.assertNotIn("private", result.text)
            embed.assert_not_awaited()
        self.assertFalse(db.list_documents(self.uid))

    def test_provider_value_and_runtime_errors_are_private(self):
        for kind in (ValueError, RuntimeError, OSError):
            with self.subTest(kind=kind), patch.object(rag, "embed_texts", side_effect=kind("private-key")):
                result = self.send(b"same", "text.md")
                self.assertNotIn("private", result.text)
                self.assertEqual(result.status_code, 502)
        self.assertFalse(db.list_documents(self.uid))

    def test_unconfigured_model_is_actionable_without_raw_sdk_errors(self):
        with patch.dict(os.environ, EMBEDDING_API_KEY=""):
            result = self.send(b"hello", "a.md")
        self.assertEqual(result.status_code, 400)
        self.assertIn("EMBEDDING_API_KEY", result.text)
