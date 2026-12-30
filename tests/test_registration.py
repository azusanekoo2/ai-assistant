"""用临时库验证可选注册策略、并发首位注册和认证输入的保密性。"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import auth
import db


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.password = secrets.token_urlsafe(16)
        self.code = secrets.token_urlsafe(24)
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "private.sqlite"
        self.enterContext(patch.dict(os.environ, {
            "DB_PATH": str(self.path),
            "JWT_SECRET_KEY": secrets.token_urlsafe(32),
            "REGISTRATION_MODE": "invite",
            "REGISTRATION_INVITE_CODE": self.code,
            "PYTHON_DOTENV_DISABLED": "1",
        }))
        db.init_db()
        import main
        self.main = main
        self.client = TestClient(main.app)

    def submit(self, name="owner", **extra):
        data = {"username": name, "password": self.password, **extra}
        response = self.client.post("/api/auth/register", json=data)
        self.assertNotIn(self.code, response.text)
        self.assertNotIn(self.password, response.text)
        return response

    def policy(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertNotIn(self.code, health.text)
        self.assertNotIn(os.environ["JWT_SECRET_KEY"], health.text)
        return health.json()["registration"]

    def test_default_is_compatible_but_explicit_unknown_and_missing_code_are_closed(self):
        del os.environ["REGISTRATION_MODE"]
        del os.environ["REGISTRATION_INVITE_CODE"]
        self.assertEqual(self.policy(), "open")
        self.assertEqual(self.submit().status_code, 200)
        with patch.object(auth, "hash_password", side_effect=AssertionError):
            for mode, code in [
                ("", ""), ("typo", self.code), ("closed", self.code), ("invite", ""),
                ("single", "short"), ("invite", "请替换" + self.code),
                ("invite", "x" * 129), ("invite", os.environ["JWT_SECRET_KEY"]),
            ]:
                with self.subTest(mode=mode):
                    os.environ.update(REGISTRATION_MODE=mode, REGISTRATION_INVITE_CODE=code)
                    self.assertEqual(self.policy(), "closed")
                    self.assertEqual(self.submit("visitor").status_code, 403)
        login = self.client.post("/api/auth/login", json={"username": "owner", "password": self.password})
        self.assertEqual(login.status_code, 200)
        self.assertNotIn(self.password, login.text)

    def test_bad_invite_fails_before_lookup_or_hashing_and_does_not_claim_documents(self):
        with db.get_conn() as conn:
            conn.execute("""INSERT INTO documents (id,filename,file_size,chunk_count,embedding_model,created_at)
                            VALUES ('legacy','old.md',42,0,'legacy','time')""")
        self.assertEqual(self.policy(), "invite")
        with patch.object(auth, "hash_password", side_effect=AssertionError), patch.object(
            db, "get_user_by_username", side_effect=AssertionError
        ):
            for fields in ({}, {"invite_code": "中文"}, {"invite_code": self.code + "-wrong"}):
                self.assertEqual(self.submit(**fields).status_code, 403)
        self.assertFalse(db.has_users())
        owner = self.submit(invite_code=" " + self.code + " ")
        self.assertEqual(owner.status_code, 200)
        other = self.submit("other", invite_code=self.code)
        self.assertEqual(other.status_code, 200)
        self.assertEqual([d["id"] for d in db.list_documents(owner.json()["user"]["id"])], ["legacy"])
        self.assertEqual(db.list_documents(other.json()["user"]["id"]), [])
        self.assertEqual(self.submit(invite_code=self.code).status_code, 409)
        self.assertEqual(self.policy(), "invite")
        self.assertNotIn(self.code.encode(), self.path.read_bytes())

    def test_single_registration_race_picks_exactly_one_owner_in_the_transaction(self):
        os.environ["REGISTRATION_MODE"] = "single"
        with db.get_conn() as conn:
            conn.execute("""INSERT INTO sessions(id, title, created_at, updated_at)
                            VALUES('old','private','1','1')""")
        self.assertEqual(self.policy(), "invite")
        self.assertEqual(self.submit().status_code, 403)
        ready = Barrier(4)

        def simultaneous_hash(_):
            # 强制所有请求完成注册策略预检之后再竞争写入。
            ready.wait(timeout=10)
            return "simulated_hash"

        with patch.object(auth, "hash_password", simultaneous_hash), ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(lambda n: self.submit(f"name{n}", invite_code=self.code), range(4)))
        self.assertEqual(sorted(r.status_code for r in replies), [200, 403, 403, 403])
        owner = next(r.json()["user"] for r in replies if r.status_code == 200)
        self.assertEqual(self.policy(), "closed")
        with patch.object(auth, "hash_password", side_effect=AssertionError):
            self.assertEqual(self.submit("other", invite_code=self.code).status_code, 403)
        self.assertEqual([s["id"] for s in db.list_sessions(owner["id"])], ["old"])
        with db.get_conn() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
        db.init_db()
        self.assertEqual(self.policy(), "closed")

    def test_registration_rolls_back_both_account_and_legacy_claim_on_error(self):
        with db.get_conn() as conn:
            conn.executescript("""
                INSERT INTO sessions (id,title,created_at,updated_at) VALUES ('old','private','1','1');
                INSERT INTO documents (id,filename,file_size,chunk_count,embedding_model,created_at)
                  VALUES ('legacy','old.md',42,0,'legacy','time');
                CREATE TRIGGER reject_change BEFORE UPDATE ON documents
                  BEGIN SELECT RAISE(ABORT,'simulated storage error'); END;
            """)
        with patch.object(auth, "hash_password", return_value="fake"):
            failed = self.submit(invite_code=self.code)
        self.assertEqual(failed.status_code, 500)
        self.assertNotIn("simulated", failed.text)
        with self.assertRaises(sqlite3.IntegrityError):
            db.create_user("first", "fake", first_only=True)
        self.assertFalse(db.has_users())
        with db.get_conn() as conn:
            conn.execute("DROP TRIGGER reject_change")
        uid = db.create_user("second", "fake", first_only=True)["id"]
        self.assertEqual([s["id"] for s in db.list_sessions(uid)], ["old"])
        self.assertEqual([d["id"] for d in db.list_documents(uid)], ["legacy"])

    def test_invalid_auth_input_is_never_reflected_in_validation_errors(self):
        for path in ("login", "register"):
            for data in ({"password": self.password * 8, "username": "owner"},
                         {"invite_code": self.code, "password": {"value": self.password}}):
                response = self.client.post(f"/api/auth/{path}", json=data)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(self.password, response.text)
                self.assertNotIn(self.code, response.text)
                self.assertIsInstance(response.json()["detail"], str)
        self.assertEqual(self.submit(invite_code=self.code * 6).status_code, 422)
        sample = self.main.RegistrationRequest(username="owner", password=self.password, invite_code=self.code)
        for secret in (self.password, self.code):
            self.assertNotIn(secret, repr(sample))
            self.assertNotIn(secret, sample.model_dump_json())
