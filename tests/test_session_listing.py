"""会话侧栏的有序分页、检索定位、账号隔离与旧客户端契约。"""

import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db
import session_listing


class ListingTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "DB_PATH": str(Path(folder) / "test.db"), "JWT_SECRET_KEY": secrets.token_urlsafe(32),
            "PYTHON_DOTENV_DISABLED": "1",
        }))
        import main
        db.init_db()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.owner, self.other = [db.create_user(name, "unused")["id"] for name in ("reader", "other")]
        self.outside = db.create_session(self.other, "外部私密对话")["id"]
        db.add_message(self.outside, "user", "绝不可见 ERR-50%_X", user_id=self.other)

    def fetch(self, method="POST", user=None, path="/api/sessions/page", expected=200, **params):
        headers = {}
        if user != "":
            headers["Authorization"] = "Bearer " + auth.create_access_token(user or self.owner, "user")
        opts = {"params": params} if method == "GET" else {"json": params}
        res = self.client.request(method, path, headers=headers, **opts)
        self.assertEqual(res.status_code, expected, res.content[:200])
        self.assertEqual(res.headers["cache-control"], "no-store")
        if user != self.other:
            self.assertNotIn(self.outside, res.text)
            self.assertNotIn("绝不可见", res.text)
        return res.json()

    def seed(self, n=128):
        # 每四条时间戳相同，置顶数量可大于一页。ID 也是游标的一部分。
        with db.get_conn() as conn:
            conn.executemany(
                """INSERT INTO sessions (id,user_id,title,pinned,created_at,updated_at)
                   VALUES (?,?,?,?,?,?)""",
                ((f"chat{i:05}", self.owner, f"测试 {i}", int(i % 3 == 0), "2025", f"2026-{i // 4:05}")
                 for i in range(n)),
            )
        return db.list_sessions(self.owner)

    def collect(self, **opts):
        results = []
        cursor = None
        while True:
            page = self.fetch(cursor=cursor, **opts)
            self.assertLessEqual(len(page["sessions"]), opts.get("limit", 40))
            if cursor or opts.get("query"):
                self.assertNotIn("latest", page)
            results.extend(page["sessions"])
            if not page["next_cursor"]:
                return results
            self.assertNotEqual(cursor, page["next_cursor"])
            cursor = page["next_cursor"]
            self.assertEqual(cursor, {k: results[-1][k] for k in ("id", "pinned", "updated_at")})

    def test_empty_first_page_latest_and_unpaged_compatibility(self):
        endpoint = "/api/sessions"
        self.assertEqual(self.fetch("GET", path=endpoint, limit=20), {"sessions": [], "next_cursor": None, "latest": None})
        rows = self.seed()
        previous = self.fetch("GET", path=endpoint)
        self.assertEqual(previous, {"sessions": rows})
        first = self.fetch("GET", path=endpoint, limit=40)
        self.assertEqual(first, self.fetch())
        self.assertEqual(first["latest"], rows[0])
        self.assertNotIn(rows[0], first["sessions"])
        self.assertTrue(all(row["pinned"] for row in first["sessions"]))
        for limit in (1, 7, 40, 100):
            self.assertEqual(self.collect(limit=limit), sorted(rows, key=lambda r: not r["pinned"]))

    def test_text_search_and_title_search_match_recent_hit_and_stable_pins(self):
        rows = self.seed(33)
        word = "ERR-50%_X"
        latest = {}
        for row in rows[::2]:
            key = row["id"]
            db.add_message(key, "user", word + " 旧结果", user_id=self.owner)
            latest[key] = db.add_message(key, "assistant", "最终 " + word + " " + "内" * 300, user_id=self.owner)
        db.add_message(rows[1]["id"], "user", "ERR-50MZX", user_id=self.owner)
        only = db.create_session(self.owner, title="标题 " + word)
        old = self.fetch(path="/api/sessions/search", query=word)
        actual = self.collect(query=" err-50%_x ", limit=3)
        self.assertEqual(actual, sorted(old["sessions"], key=lambda r: not r["pinned"]))
        self.assertEqual(len(actual), len(latest) + 1)
        for row in actual:
            if row["id"] == only["id"]:
                self.assertIsNone(row["excerpt"])
                self.assertIsNone(row["match_id"])
            else:
                self.assertEqual(row["match_id"], latest[row["id"]]["id"])
                self.assertIn("最终", row["excerpt"])
                self.assertLessEqual(len(row["excerpt"]), 96)

    def test_seek_remains_valid_when_cursor_row_deleted_and_new_head_inserted(self):
        previous = sorted(self.seed(72), key=lambda r: not r["pinned"])
        cursor = self.fetch(limit=6)["next_cursor"]
        self.assertTrue(db.delete_session(cursor["id"], self.owner))
        db.create_session(self.owner, "更新")
        with db.get_conn() as conn:
            conn.execute("UPDATE sessions SET pinned=1, updated_at='9999' WHERE user_id=? AND title='更新'", (self.owner,))
        self.assertEqual(self.fetch(cursor=cursor, limit=5)["sessions"], previous[6:11])
        self.assertEqual(self.fetch(limit=1)["sessions"][0]["title"], "更新")

    def test_client_cursor_only_sets_position_and_never_selects_an_owner(self):
        self.fetch(expected=401, user="")
        self.seed(16)
        foreign = db.get_session(self.outside, self.other)
        cursor = {k: foreign[k] for k in ("id", "updated_at", "pinned")}
        result = self.fetch(cursor=cursor)
        self.assertTrue(all(item["user_id"] == self.owner for item in result["sessions"]))
        self.assertEqual(self.fetch(query="外部私密对话")["sessions"], [])
        self.assertEqual(len(self.fetch(user=self.other)["sessions"]), 1)
        self.fetch("GET", path="/api/sessions", limit=0, expected=422)
        for invalid in [
            {"user_id": self.other}, {"cursor": dict(cursor, user_id=self.other)},
            {"cursor": {"id": "only"}}, {"cursor": dict(cursor, pinned="true")}, {"limit": False},
            {"limit": 101}, {"limit": -1}, {"query": None}, {"cursor": dict(cursor, updated_at="")},
        ]:
            error = self.fetch(expected=422, **invalid)
            self.assertNotIn(self.other, str(error))

    def test_last_page_no_overfetch_and_bounded_result(self):
        self.seed(80)
        initial = self.fetch()
        self.assertIsNotNone(initial["next_cursor"])
        self.assertIsNone(self.fetch(cursor=initial["next_cursor"])["next_cursor"])
        self.assertEqual(len(session_listing.page(self.owner, limit=1)["sessions"]), 1)
        with self.assertRaises(ValueError):
            session_listing.page(self.owner, limit=-1)
