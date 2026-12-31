"""跨 Windows 与其他编辑器的带标记文本在预检、预览、导入与检索中保持一致。"""

import codecs
import hashlib
from unittest.mock import patch

from tests.test_import_review import ImportReviewFixture
import auth
import db
import text_decoding

FORMATS = (
    (codecs.BOM_UTF16_LE, "utf-16-le", "UTF-16 LE", "utf16"),
    (codecs.BOM_UTF16_BE, "utf-16-be", "UTF-16 BE", "utf16"),
    (codecs.BOM_UTF32_LE, "utf-32-le", "UTF-32 LE", "utf32"),
    (codecs.BOM_UTF32_BE, "utf-32-be", "UTF-32 BE", "utf32"),
)


class EncodingTests(ImportReviewFixture):
    def preflight(self, raw, kind, user=None):
        res = self.client.post("/api/documents/keyword/preflight", json={
            "kind": kind, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
        }, headers={"Authorization": "Bearer " + auth.create_access_token(user or self.a, "user")})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["cache-control"], "no-store")
        return res.json()

    def upload(self, raw, code=200, keyword=True):
        res = self.client.post("/api/documents/keyword" if keyword else "/api/documents",
                               files={"file": ("记录.md", raw)},
                               headers={"Authorization": "Bearer " + auth.create_access_token(self.a, "user")})
        self.assertEqual(res.status_code, code, res.content[:120])
        return res.json()

    def test_both_byte_orders_for_both_encodings_including_non_bmp(self):
        for marker, codec, label, kind in FORMATS:
            with self.subTest(encoding=label):
                line = f"巡检 {label} 🧭 抄表 12.5 𠮷"
                raw = marker + ("  " + line + "\r\n").encode(codec)
                preview = self.call(raw=raw)
                self.assertEqual(preview["format"], label)
                self.assertFalse(preview["warnings"])
                self.assertEqual(preview["characters"], len(line))
                self.assertEqual(preview["samples"], [{"chunk_index": 1, "content": line}])
                plan = preview["options"]["keyword"]["plan_id"]
                result = self.confirm(plan, mode="keyword", raw=raw)
                self.assertFalse(result["reused"])
                self.assertEqual(self.preflight(raw, kind)["document"]["id"], result["id"])
                self.assertEqual(self.preflight(raw, "text"), {"status": "missing"})
                self.assertEqual(self.preflight(raw, kind, self.b), {"status": "missing"})
                self.assertEqual(self.upload(raw)["id"], result["id"])
                chunks = [r["content"] for r in db.get_all_chunks(self.a) if r["doc_id"] == result["id"]]
                self.assertEqual(chunks, [line])
        self.embed.assert_not_awaited()

    def test_same_visible_text_deduplicates_across_encodings_and_names(self):
        text = "报告摘要 低压电路 𠮷"
        inputs = [text.encode(), codecs.BOM_UTF8 + text.encode(), text.encode("gb18030")]
        inputs += [bom + text.encode(codec) for bom, codec, *_ in FORMATS]
        previews = [self.call(raw=raw) for raw in inputs]
        self.assertEqual(len({r["group"] for r in previews}), 1)
        self.assertEqual(len({r["options"]["hybrid"]["plan_id"] for r in previews}), len(inputs))
        doc = self.confirm(previews[0]["options"]["hybrid"]["plan_id"], raw=inputs[0])
        for raw in inputs[1:]:
            self.assertEqual(self.upload(raw, keyword=False), {**doc, "reused": True})
        self.assertEqual(self.embed.await_count, 1)
        self.assertEqual(len(db.list_documents(self.a)), 1)
        self.assertEqual(db.get_all_chunks(self.a)[0]["content"], text)

    def test_truncation_surrogates_and_invalid_codepoints_do_not_fall_back_or_claim(self):
        for marker, codec, _, _ in FORMATS:
            bad = marker + "隐私条目".encode(codec)
            for raw in (bad[:-1], bad + "\ud800".encode(codec, "surrogatepass")):
                with self.subTest(codec=codec, size=len(raw)):
                    for result in (self.call(raw=raw, code=400), self.upload(raw, 400),
                                   self.upload(raw, 400, keyword=False)):
                        self.assertIn("UTF-16", result["detail"])
                        self.assertNotIn("隐私", str(result))
            self.call(raw=marker, code=400)
        self.call(raw=codecs.BOM_UTF32_BE + (0x110000).to_bytes(4), code=400)
        self.clean()

    def test_old_bad_decode_is_preserved_but_not_reused_by_the_new_preflight(self):
        line = "归档说明 2026"
        raw = codecs.BOM_UTF16_LE + line.encode("utf-16-le")
        with patch.object(text_decoding, "detect", return_value=("text", "UTF-8")):
            previous = self.upload(raw)
        self.assertEqual(self.preflight(raw, "text")["document"]["id"], previous["id"])
        self.assertEqual(self.preflight(raw, "utf16"), {"status": "missing"})
        fixed = self.upload(raw)
        self.assertNotEqual(previous["id"], fixed["id"])
        self.assertEqual(self.preflight(raw, "utf16")["document"]["id"], fixed["id"])
        contents = {c["doc_id"]: c["content"] for c in db.get_all_chunks(self.a)}
        self.assertEqual(contents[fixed["id"]], line)
        self.assertNotEqual(contents[previous["id"]], line)
        self.assertEqual(len(contents), 2)
        self.embed.assert_not_awaited()
