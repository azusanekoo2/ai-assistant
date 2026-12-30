"""顺序对齐、分页、账号隔离、只读快照和重复段落的工作量上限。"""

import os
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db
import document_comparison as comparison
import rag
import upload_index


def lcs_length(a, b):
    # 与生产算法独立的小输入动态规划基准。
    previous = [0] * (len(b) + 1)
    for x in a:
        current = [0]
        for j, y in enumerate(b):
            current.append(previous[j] + 1 if x == y else max(previous[j + 1], current[-1]))
        previous = current
    return previous[-1]


class AlignmentTests(unittest.TestCase):
    def verify(self, left, right, *, simplified=False):
        rows, reduced = comparison.align(left, right)
        self.assertEqual(reduced, simplified)
        rows = list(rows)
        self.assertEqual([a for _, a, _ in rows if a is not None], list(range(1, len(left) + 1)))
        self.assertEqual([b for _, _, b in rows if b is not None], list(range(1, len(right) + 1)))
        for kind, a, b in rows:
            if a is None:
                self.assertEqual(kind, "added")
            elif b is None:
                self.assertEqual(kind, "removed")
            else:
                self.assertEqual(kind, "equal" if left[a - 1] == right[b - 1] else "changed")
        return rows

    def test_insert_replace_delete_and_repeated_middle(self):
        left = ["A", "B", "C", "D", "D", "E", "F"]
        right = ["A", "X", "B", "K", "D", "D", "F"]
        self.assertEqual(self.verify(left, right), [
            ("equal", 1, 1), ("added", None, 2), ("equal", 2, 3), ("changed", 3, 4),
            ("equal", 4, 5), ("equal", 5, 6), ("removed", 6, None), ("equal", 7, 7),
        ])

    def test_deterministic_random_alignments_match_independent_optimum(self):
        rnd = random.Random(7591)
        for _ in range(1000):
            a, b = [[rnd.randrange(6) for _ in range(rnd.randrange(21))] for _ in range(2)]
            rows = self.verify(a, b)
            self.assertEqual(sum(kind == "equal" for kind, _, _ in rows), lcs_length(a, b), (a, b))

    def test_long_repeated_sections_use_unique_anchors_without_dropping_positions(self):
        a = ["left"] + ["same"] * 2000 + ["anchor"] + ["same"] * 2000 + ["old"]
        b = ["right"] + ["same"] * 2500 + ["anchor"] + ["same"] * 2200 + ["new"]
        rows = self.verify(a, b, simplified=True)
        self.assertIn(("equal", 2002, 2502), rows)
        self.assertEqual(sum(kind == "added" for kind, _, _ in rows), 700)
        # 相同长文、或仅末尾有改动时，先排除相等段，无需触发简化。
        self.assertTrue(all(kind == "equal" for kind, _, _ in self.verify(a, a)))
        self.assertEqual(self.verify(a, a[:-1])[-1], ("removed", len(a), None))


class ComparisonApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(tmp.name) / "comparison.db"),
                                     JWT_SECRET_KEY="t" * 48, PYTHON_DOTENV_DISABLED="1"))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(who, "unused")["id"] for who in ("one", "two")]
        self.left = self.doc(self.a, ["原文", "相同", "提交 2 份", "最后一段"])
        self.right = self.doc(self.a, ["相同", "提交 3 份", "最后一段", "新增正文"], hybrid=False)
        self.foreign = self.doc(self.b, ["另一账号的正文"])
        self.embed = self.enterContext(patch.object(rag, "embed_texts"))

    def tearDown(self):
        self.embed.assert_not_awaited()

    def doc(self, owner, contents, hybrid=True):
        upload = None
        if not hybrid:
            upload = upload_index.Upload.prepare(owner, contents, "", "", keyword_only=True)
            with db.get_conn() as conn:
                self.assertIsNone(upload.claim(conn))
        return db.create_document_with_chunks(
            owner, "手册.md", 80, "private-model" if hybrid else "", contents,
            [[1., .5]] * len(contents) if hybrid else None, upload=upload,
        )["id"]

    def request(self, ids=None, owner=None, *, expected=200, **params):
        token = auth.create_access_token(owner or self.a, "owner")
        data = {"document_ids": [self.left, self.right] if ids is None else ids, **params}
        result = self.client.post("/api/documents/compare", headers={"Authorization": f"Bearer {token}"}, json=data)
        self.assertEqual(result.status_code, expected, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        for private in ("private-model", "另一账号的正文", "embedding", "fingerprint", "user_id", "source_key"):
            self.assertNotIn(private, result.text)
        return result.json()

    def test_identical_names_order_and_paged_changes(self):
        chunks = db.get_all_chunks(self.a)
        first = self.request(limit=2)
        self.assertEqual(first["counts"], {"equal": 2, "changed": 1, "removed": 1, "added": 1})
        self.assertEqual(first["left"]["id"], self.left)
        self.assertEqual(first["right"]["id"], self.right)
        self.assertEqual(first["total"], 3)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["rows"], [
            {"kind": "removed", "left": {"chunk_index": 1, "content": "原文"}, "right": None},
            {"kind": "changed", "left": {"chunk_index": 3, "content": "提交 2 份"},
             "right": {"chunk_index": 2, "content": "提交 3 份"}},
        ])
        more = self.request(limit=2, offset=2)
        self.assertEqual(more["rows"][0]["right"]["chunk_index"], 4)
        self.assertIsNone(more["rows"][0]["left"])
        self.assertFalse(more["has_more"])
        self.assertEqual(self.request(offset=9)["rows"], [])
        self.assertEqual(self.request(include_equal=True)["total"], 5)
        self.assertEqual(self.request([self.right, self.left])["rows"][0]["kind"], "added")
        self.assertEqual(db.get_all_chunks(self.a), chunks)
        self.assertEqual(len(db.list_documents(self.a)), 2)
        self.assertEqual(db.list_sessions(self.a), [])

    def test_equal_content_across_modes_and_no_access_to_other_users(self):
        same = self.doc(self.a, ["原文", "相同", "提交 2 份", "最后一段"], hybrid=False)
        exact = self.request([self.left, same])
        self.assertEqual((exact["total"], exact["counts"]["equal"]), (0, 4))
        self.assertEqual(exact["rows"], [])
        hidden = self.request([self.left, self.foreign], expected=404)
        for ids in ([self.foreign, self.left], [self.left, "missing"]):
            self.assertEqual(self.request(ids, expected=404), hidden)
        self.assertEqual(self.request(owner=self.b, expected=404), hidden)
        response = self.client.post("/api/documents/compare", json={"document_ids": [same, self.left]})
        self.assertEqual(response.status_code, 401)
        self.request(user_id=self.b, expected=422)
        for ids in ([self.left], [self.left, self.left], [self.left, same, self.right]):
            self.request(ids, expected=400)
        for data in ({"offset": -1}, {"limit": 13}, {"limit": True}, {"include_equal": "no"}):
            self.request(expected=422, **data)

    def test_missing_or_duplicate_legacy_positions_are_not_claimed_equal(self):
        with db.get_conn() as conn:
            conn.execute("""UPDATE doc_chunks SET chunk_index=1 WHERE chunk_index=2
                            AND doc_id IN (SELECT id FROM documents WHERE user_id=? AND id=?)""",
                         (self.a, self.left))
        self.request(expected=409)

    def test_delete_during_comparison_cannot_mix_snapshots_or_restore_document(self):
        original = comparison._signatures
        def during(conn, user_id, doc):
            if doc["id"] == self.left:
                self.assertTrue(db.delete_document(self.right, self.a))
            return original(conn, user_id, doc)

        with patch.object(comparison, "_signatures", side_effect=during):
            self.assertEqual(self.request()["rows"][-1]["right"]["content"], "新增正文")
        self.request(expected=404)
