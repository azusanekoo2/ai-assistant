"""只在隔离项目目录测试备份、恢复、WAL、故障与保留策略。"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import db
from deploy import sqlite_snapshot as snapshots


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="snapshot 演练 '目录 % ")
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        self.storage = self.project / "data"
        self.src = self.storage / "chat.db"
        self.directory = self.project / "backups"
        db.init_db(self.src)
        self.owner = db.create_user("test", "unused", self.src)["id"]
        self.sid = db.create_session(self.owner, db_path=self.src)["id"]
        self.enterContext(patch("builtins.print"))

    def copy(self):
        return snapshots.backup(self.project)

    def test_live_wal_keeps_committed_rows_not_uncommitted_and_valid_old_snapshot(self):
        with closing(sqlite3.connect(self.src)) as live:
            live.execute("PRAGMA wal_autocheckpoint=0")
            live.execute("BEGIN")
            live.execute("SELECT title FROM sessions WHERE user_id=? AND id=?", (self.owner, self.sid)).fetchone()
            db.add_message(self.sid, "user", "已确认", user_id=self.owner, db_path=self.src)
            self.assertGreater(Path(str(self.src) + "-wal").stat().st_size, 32)
            live.rollback()
            live.execute("""UPDATE sessions SET title='尚未提交' WHERE user_id=? AND id=?""", (self.owner, self.sid))
            first = self.copy()
            live.commit()
            second = self.copy()
        self.assertNotEqual(first, second)
        self.assertEqual(first.stat().st_size, second.stat().st_size)
        self.assertEqual(len(list(self.directory.glob("*.db"))), 2)
        for path in (first, second):
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertFalse(any(p.exists() for p in snapshots._sidecars(path)))
            snapshots.verify(path)
        restored = snapshots.snapshot(first, self.project / "新目录" / "restored.db")
        self.assertEqual(db.get_session(self.sid, self.owner, restored)["title"], "已确认")
        self.assertEqual(db.get_messages(self.sid, user_id=self.owner, db_path=restored)[0]["content"], "已确认")
        self.assertEqual(db.get_session(self.sid, self.owner, second)["title"], "尚未提交")
        self.assertEqual(db.get_session(self.sid, self.owner, self.src)["title"], "尚未提交")

    def test_same_time_concurrent_backups_never_overwrite(self):
        with patch.object(snapshots, "datetime") as dt:
            dt.now.return_value.strftime.return_value = "20260101-090000-123456"
            with ThreadPoolExecutor(max_workers=4) as workers:
                files = list(workers.map(lambda _: self.copy(), range(4)))
        self.assertEqual(len(set(files)), 4)
        for filename in files:
            snapshots.verify(filename)
        self.assertFalse(list(self.directory.glob("*.part*")))

    def test_failure_preserves_all_previous_copies_and_no_incomplete_file(self):
        saved = [self.copy() for _ in range(7)]
        before = {f: f.read_bytes() for f in saved}
        for fail in ("verify", "os.link"):
            with self.subTest(failure=fail), patch("deploy.sqlite_snapshot." + fail, side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    self.copy()
            self.assertEqual({f: f.read_bytes() for f in self.directory.iterdir()}, before)

    def test_reject_overwrite_wal_symlinks_and_racing_destination(self):
        target = self.project / "recovery.db"
        for file in [target, *snapshots._sidecars(target)]:
            file.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                snapshots.snapshot(self.src, target)
            self.assertEqual(file.read_bytes(), b"existing")
            file.unlink()
        with self.assertRaises(FileExistsError):
            snapshots.snapshot(self.src, self.src)
        if os.name == "posix":
            target.symlink_to(self.project / "not-present.db")
            with self.assertRaises(FileExistsError):
                snapshots.snapshot(self.src, target)
            self.assertTrue(target.is_symlink())
            target.unlink()
        original = os.link
        def simulated_race(source, dest):
            Path(dest).write_bytes(b"race")
            original(source, dest)
        with patch("deploy.sqlite_snapshot.os.link", side_effect=simulated_race):
            with self.assertRaises(FileExistsError):
                snapshots.snapshot(self.src, target)
        self.assertEqual(target.read_bytes(), b"race")
        self.assertFalse(list(self.project.glob("*.part*")))

    def test_rotation_only_recognizes_backup_names_and_standalone_files(self):
        original = self.copy()
        manual = ["chat-20260101-101010 copy.db", "manual.db", "chat-20260101-101011.db"]
        for name in manual:
            (self.directory / name).write_bytes(b"manual")
        (self.directory / (manual[-1] + "-wal")).write_bytes(b"wal")
        if os.name == "posix":
            (self.directory / "chat-20260101-111111.db").symlink_to(self.src)
        legacy = self.directory / "chat-20260101-101010.db"
        shutil.copyfile(original, legacy)
        for _ in range(8):
            newest = self.copy()
        self.assertFalse(original.exists())
        self.assertFalse(legacy.exists())
        snapshots.verify(newest)
        self.assertEqual(len(list(self.directory.glob("chat-*-*-*-????????.db"))), 7)
        for name in manual:
            self.assertEqual((self.directory / name).read_bytes(), b"manual")
        if os.name == "posix":
            self.assertTrue((self.directory / "chat-20260101-111111.db").is_symlink())
        snapshots.verify(self.src)

    def test_refuses_missing_corrupt_unrelated_and_invalid_foreign_keys(self):
        other = self.project / "broken.db"
        target = self.project / "not-published.db"
        with self.assertRaises(ValueError):
            snapshots.snapshot(other, target)
        self.assertFalse(other.exists())
        other.write_bytes(b"not sqlite")
        with self.assertRaises(sqlite3.Error):
            snapshots.snapshot(other, target)
        other.unlink()
        with closing(sqlite3.connect(other)) as conn:
            conn.execute("CREATE TABLE unrelated (value TEXT)")
        with self.assertRaises(ValueError):
            snapshots.snapshot(other, target)
        with closing(sqlite3.connect(self.src)) as conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("INSERT INTO doc_chunks(doc_id,chunk_index,content,embedding) VALUES('missing',1,'test',X'')")
            conn.commit()
        with self.assertRaisesRegex(ValueError, "外键"):
            snapshots.snapshot(self.src, target)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.project.glob("*.part*")))

    @unittest.skipUnless(shutil.which("bash") and shutil.which("python3"), "需要 Linux Bash")
    def test_original_shell_entry_and_cli_restore_in_directory_with_spaces(self):
        deploy = self.project / "deploy"
        deploy.mkdir()
        for name in ("backup_db.sh", "sqlite_snapshot.py"):
            shutil.copyfile(ROOT / "deploy" / name, deploy / name)
        subprocess.run(["bash", deploy / "backup_db.sh"], check=True, capture_output=True)
        backup, = self.directory.glob("*.db")
        cmd = [sys.executable, deploy / "sqlite_snapshot.py"]
        dest = self.project / "test restore.db"
        subprocess.run(cmd + ["verify", backup], check=True, capture_output=True)
        subprocess.run(cmd + ["restore", backup, dest], check=True, capture_output=True)
        self.assertNotEqual(subprocess.run(cmd + ["restore", backup, dest], capture_output=True).returncode, 0)
        self.assertEqual(db.get_user_by_id(self.owner, dest)["username"], "test")
