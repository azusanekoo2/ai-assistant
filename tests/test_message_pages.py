"""离线验证长对话向前翻页、历史消息和搜索都绑定当前用户与会话。"""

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


class MessagePages(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.dict(os.environ, DB_PATH=str(Path(folder.name) / "pages.db"),
                                     JWT_SECRET_KEY="i" * 48, PYTHON_DOTENV_DISABLED="1"))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.a, self.b = [db.create_user(n, "unused")["id"] for n in ("alpha", "beta")]
        self.first, self.second, self.outside = [
            db.create_session(uid)["id"] for uid in (self.a, self.a, self.b)
        ]

    def get(self, sid, user=None, **params):
        headers = {"Authorization": "Bearer " + auth.create_access_token(user or self.a, "test")}
        return self.client.get(f"/api/sessions/{sid}/messages", params=params, headers=headers)

    def test_keyset_pagination_preserves_all_fields_on_appends(self):
        expected = []
        for index in range(37):
            role = "user" if index % 2 == 0 else "assistant"
            message = db.add_message(self.first, role, f"item {index}", user_id=self.a,
                                     document_scope=[{"id": "ref", "filename": "doc.md"}] if role == "user" else [],
                                     sources=[{"chunk_index": index}], trace={"rounds": 1}, completion_tokens=index)
            expected.append(message)
            if index % 3 == 0:
                db.add_message(self.second, role, "do not include", user_id=self.a)
                db.add_message(self.outside, role, "unrelated", user_id=self.b)
        self.assertEqual(self.get(self.first).json()["messages"], expected)
        latest = self.get(self.first, limit=10).json()
        self.assertEqual(latest["messages"], expected[-10:])
        self.assertTrue(latest["has_more"])
        self.assertEqual(latest["before_id"], expected[-10]["id"])
        db.add_message(self.first, "assistant", "later", user_id=self.a)
        cursor = latest
        actual = latest["messages"]
        for _ in range(4):
            if not cursor["has_more"]:
                break
            cursor = self.get(self.first, before_id=cursor["before_id"], limit=10).json()
            actual = cursor["messages"] + actual
        self.assertIsNone(cursor["before_id"])
        self.assertFalse(cursor["has_more"])
        self.assertEqual(actual, expected)
        self.assertEqual(self.get(self.first, before_id=expected[0]["id"]).json()["messages"], [])
        self.assertEqual(self.get(self.first, limit=1).json()["messages"][0]["content"], "later")
        db.init_db()
        self.assertEqual(len(self.get(self.first, limit=99).json()["messages"]), 38)

    def test_page_ownership_and_input_ranges(self):
        for sid in (self.first, self.second):
            self.assertEqual(self.get(sid, self.b, before_id=999999).status_code, 404)
            self.assertEqual(self.get(sid, self.a, limit=1).json()["messages"], [])
        self.assertEqual(self.get(self.outside).status_code, 404)
        self.assertEqual(self.client.get(f"/api/sessions/{self.first}/messages?limit=20").status_code, 401)
        for params in ({"limit": 0}, {"limit": 101}, {"before_id": -1}, {"before_id": 2**63}):
            self.assertEqual(self.get(self.first, **params).status_code, 422)
        db.delete_session(self.first, self.a)
        self.assertEqual(self.get(self.first, limit=20).status_code, 404)

    def test_search_literal_percent_and_case_remain_scoped(self):
        for sid, owner in ((self.first, self.a), (self.outside, self.b)):
            for _ in range(2):
                db.add_message(sid, "assistant", "on duty AB-12 配额 50%_today", user_id=owner)
        db.add_message(self.second, "user", "普通会话", user_id=self.a)
        for query in ("%", "_", "配额", "ab-12", "50%_Today"):
            self.assertEqual([s["id"] for s in db.search_sessions(self.a, query)], [self.first])
            self.assertEqual([s["id"] for s in db.search_sessions(self.b, query)], [self.outside])
        self.assertEqual(db.search_sessions(self.a, "f" * 60000), [])

    def test_match_target_and_short_excerpt_survive_title_only_and_literal_chars(self):
        db.add_message(self.first, "assistant", "早期 AB_5%", user_id=self.a)
        db.add_message(self.outside, "assistant", "秘密 AB_5%", user_id=self.b)
        last = db.add_message(self.first, "assistant", "值" * 180 + "AB_5%" + "班" * 180, user_id=self.a)
        db.add_message(self.first, "assistant", "ABa55", user_id=self.a)
        title = db.create_session(self.a, title="ab_5% 标题")
        matches = db.search_sessions(self.a, "ab_5%")
        self.assertEqual([m["id"] for m in matches], [title["id"], self.first])
        self.assertIsNone(matches[0]["match_id"])
        self.assertIsNone(matches[0]["excerpt"])
        self.assertEqual(matches[1]["match_id"], last["id"])
        self.assertIn("AB_5%", matches[1]["excerpt"])
        self.assertLessEqual(len(matches[1]["excerpt"]), 96)
        self.assertNotIn("秘密", str(matches))

    def test_anchored_window_with_interleaving_forward_backward_and_new_messages(self):
        items = []
        for i in range(63):
            items.append(db.add_message(self.first, "user", f"target {i}", user_id=self.a))
            db.add_message(self.second, "user", "elsewhere", user_id=self.a)
        center = items[22]["id"]
        page = self.get(self.first, around_id=center, limit=9).json()
        self.assertEqual(page["target_id"], center)
        self.assertEqual(page["messages"], items[18:27])
        self.assertEqual(page["before_id"], items[18]["id"])
        self.assertEqual(page["after_id"], items[26]["id"])
        items.append(db.add_message(self.first, "assistant", "newer", user_id=self.a))
        before, after, loaded = page["before_id"], page["after_id"], page["messages"]
        while before:
            earlier = self.get(self.first, before_id=before, limit=11).json()
            self.assertLess(earlier["messages"][-1]["id"], before)
            loaded = earlier["messages"] + loaded
            before = earlier["before_id"]
        while after:
            later = self.get(self.first, after_id=after, limit=11).json()
            self.assertGreater(later["messages"][0]["id"], after)
            loaded += later["messages"]
            after = later["after_id"]
        self.assertEqual(loaded, items)
        self.assertEqual(self.get(self.first, after_id=loaded[-1]["id"]).json()["messages"], [])

    def test_anchor_edges_and_small_pages(self):
        items = [db.add_message(self.first, "user", f"item {i}", user_id=self.a) for i in range(13)]
        for n in (1, 2, 6, 13, 20):
            for i in (0, 1, 7, 11, 12):
                with self.subTest(n=n, i=i):
                    page = self.get(self.first, around_id=items[i]["id"], limit=n).json()
                    rows = page["messages"]
                    self.assertEqual(len(rows), min(n, len(items)))
                    self.assertIn(items[i], rows)
                    self.assertEqual(rows, items[items.index(rows[0]):items.index(rows[-1]) + 1])
                    self.assertEqual(bool(page["before_id"]), rows[0] != items[0])
                    self.assertEqual(bool(page["after_id"]), rows[-1] != items[-1])

    def test_anchor_must_be_in_owned_session_and_position_exclusive(self):
        owned = db.add_message(self.first, "user", "mine", user_id=self.a)["id"]
        another = db.add_message(self.second, "user", "also mine", user_id=self.a)["id"]
        foreign = db.add_message(self.outside, "user", "secret", user_id=self.b)["id"]
        for target in [another, foreign, 2**63 - 1]:
            self.assertEqual(self.get(self.first, around_id=target).status_code, 404)
        self.assertEqual(self.get(self.first, self.b, around_id=owned).status_code, 404)
        self.assertEqual(self.get(self.first, self.b, after_id=owned).status_code, 404)
        self.assertNotIn("secret", self.get(self.first, after_id=foreign).text)
        for params in [dict(around_id=owned, before_id=another), dict(after_id=owned, before_id=another),
                       dict(around_id=owned, after_id=another)]:
            self.assertEqual(self.get(self.first, **params).status_code, 400)
        for params in [dict(around_id=0), dict(after_id=-1), dict(around_id=2**63)]:
            self.assertEqual(self.get(self.first, **params).status_code, 422)

    def test_private_session_search_matches_legacy_and_hides_other_owners(self):
        text = "单据编号%_A"
        saved = db.add_message(self.first, "user", text, user_id=self.a)
        db.add_message(self.outside, "user", text + " 另一账号私密记录", user_id=self.b)
        endpoint = "/api/sessions/search"
        headers = {"Authorization": "Bearer " + auth.create_access_token(self.a, "test")}
        response = self.client.post(endpoint, headers=headers, json={"query": text})
        legacy = self.client.get("/api/sessions", headers=headers, params={"q": text})
        self.assertEqual(response.json(), legacy.json())
        self.assertEqual(response.headers["cache-control"], "no-store")
        match, = response.json()["sessions"]
        self.assertEqual((match["id"], match["match_id"]), (self.first, saved["id"]))
        self.assertNotIn("另一账号", response.text)
        self.assertEqual(self.client.post(endpoint, json={"query": text}).status_code, 401)
        for fields in ({"query": text, "user_id": self.b}, {"query": "  "}, {"query": [text]}):
            error = self.client.post(endpoint, headers=headers, json=fields)
            self.assertEqual(error.status_code, 422)
            self.assertNotIn(text, error.text)
