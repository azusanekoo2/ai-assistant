"""在临时 ASGI 应用里逐段发送合成上传数据，检查解析前鉴权和资源回收。"""

import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db
import rag
import upload_transport


UPLOADS = (
    "/api/documents", "/api/documents/keyword",
    "/api/documents/import/inspect", "/api/documents/import/confirm",
)
PREFIX = b'--example\r\nContent-Disposition: form-data; name="file"; filename="example.txt"\r\n\r\n'
END = b"\r\n--example--\r\n"
MIME = {"Content-Type": "multipart/form-data; boundary=example"}


class UploadTransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(folder) / "upload.sqlite"),
                           PYTHON_DOTENV_DISABLED="1", JWT_SECRET_KEY=secrets.token_urlsafe(32),
                           EMBEDDING_API_KEY="offline"))
        import main
        db.init_db()
        self.uid = db.create_user("owner", "unused")["id"]
        self.auth = {"Authorization": "Bearer " + auth.create_access_token(self.uid, "owner")}
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test"))
        self.embed = self.enterContext(patch.object(rag, "embed_texts", side_effect=AssertionError("unexpected model")))

    def assert_untouched(self):
        self.embed.assert_not_awaited()
        self.assertFalse(db.list_documents(self.uid))
        with db.get_conn() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM document_uploads WHERE user_id=?", (self.uid,)).fetchone()[0], 0)

    async def test_all_file_endpoints_verify_login_before_reading_a_byte(self):
        missing = {"Authorization": "Bearer " + auth.create_access_token("gone", "old")}
        for url in UPLOADS:
            for header in ({}, missing):
                consumed = []

                async def body():
                    consumed.append(True)
                    yield PREFIX + b"private" + END

                response = await self.client.post(url, headers={**MIME, **header}, content=body())
                self.assertEqual(response.status_code, 401, url)
                self.assertFalse(consumed, url)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assert_untouched()

    async def test_oversized_declared_length_is_rejected_before_read_and_still_has_cors_headers(self):
        headers = {**MIME, **self.auth, "Origin": "http://localhost:5173",
                   "Content-Length": str(rag.MAX_FILE_SIZE + upload_transport.FORM_OVERHEAD + 1)}
        for url in UPLOADS:
            consumed = []

            async def body():
                consumed.append(True)
                yield b"x"

            response = await self.client.post(url, headers=headers, content=body())
            self.assertEqual(response.status_code, 413)
            self.assertEqual(response.headers["Access-Control-Allow-Origin"], headers["Origin"])
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertFalse(consumed)
        self.assert_untouched()

    async def test_no_length_or_small_declared_length_enforces_stream_cap_and_closes_partial_file(self):
        opened = []

        def tracking(*args, **kwargs):
            file = tempfile.SpooledTemporaryFile(*args, **kwargs)
            opened.append(file)
            return file

        with patch("starlette.formparsers.SpooledTemporaryFile", side_effect=tracking), \
                patch.object(rag, "MAX_FILE_SIZE", 1024 * 1024 + 1024):
            for url in UPLOADS:
                for extra in ({}, {"Content-Length": "512"}):
                    read = []
                    opened.clear()

                    async def body():
                        read.append("file")
                        yield PREFIX + b"p" * rag.MAX_FILE_SIZE
                        read.append("over")
                        yield b"q" * upload_transport.FORM_OVERHEAD
                        read.append("end")
                        yield END

                    response = await self.client.post(url, headers={**MIME, **self.auth, **extra}, content=body())
                    self.assertEqual(response.status_code, 413, (url, response.text))
                    self.assertNotIn("example.txt", response.text)
                    self.assertEqual(read, ["file", "over"])
                    self.assertEqual(len(opened), 1)
                    self.assertTrue(opened[0].closed)
        self.assert_untouched()

    async def test_only_one_file_is_allowed_in_each_request(self):
        files = [("file", ("first.txt", b"a")), ("file", ("second.txt", b"b"))]
        for url in UPLOADS:
            result = await self.client.post(url, files=files, headers=self.auth)
            self.assertEqual(result.status_code, 400)
            self.assertNotIn("second.txt", result.text)
        self.assert_untouched()

    async def test_confirm_at_exact_limit_preserves_file_size_owner_and_dedup(self):
        data = "临时档案📦\n".encode()
        headers = {**MIME, **self.auth}

        async def split():
            for chunk in (PREFIX[:5], PREFIX[5:], data[:3], data[3:], END):
                yield chunk

        with patch.object(rag, "MAX_FILE_SIZE", len(data)):
            preview = await self.client.post(UPLOADS[2], content=split(), headers=headers)
            self.assertEqual(preview.status_code, 200)
            plan = preview.json()["options"]["keyword"]["plan_id"]
            self.assert_untouched()
            confirmed = await self.client.post(UPLOADS[3], headers=self.auth,
                                                files={"file": ("example.txt", data)},
                                                data={"mode": "keyword", "confirmed": "true", "plan_id": plan})
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
            again = await self.client.post(UPLOADS[1], content=split(), headers=headers)
            self.assertTrue(again.json()["reused"])
            self.assertEqual(confirmed.json()["id"], again.json()["id"])
            oversized = await self.client.post(UPLOADS[1], headers=headers, content=PREFIX + data + b"1" + END)
            self.assertEqual(oversized.status_code, 400)
        self.assertEqual(len(db.list_documents(self.uid)), 1)
        self.assertEqual(db.list_documents(self.uid)[0]["file_size"], len(data))
        self.embed.assert_not_awaited()

    async def test_identity_rechecked_after_body_is_read(self):
        async def body():
            yield PREFIX
            with db.get_conn() as conn:
                conn.execute("DELETE FROM users WHERE id=?", (self.uid,))
            yield b"belongs to original user" + END

        result = await self.client.post(UPLOADS[1], headers={**MIME, **self.auth}, content=body())
        self.assertEqual(result.status_code, 401)
        self.assert_untouched()

    async def test_file_route_rejects_non_file_payload_and_unexpected_length(self):
        for length in ("-1", "unknown"):
            response = await self.client.post(UPLOADS[0], headers={**self.auth, "Content-Length": length})
            self.assertEqual(response.status_code, 400)
        for url in UPLOADS:
            response = await self.client.post(url, headers=self.auth, json={"file": "not a file"})
            self.assertEqual(response.status_code, 415)
        self.assert_untouched()

    async def test_many_extra_fields_are_rejected_before_processing(self):
        result = await self.client.post(UPLOADS[1], files={"file": ("a.txt", b"test")},
                                        data={str(i): "x" for i in range(9)}, headers=self.auth)
        self.assertEqual(result.status_code, 400)
        self.assert_untouched()
