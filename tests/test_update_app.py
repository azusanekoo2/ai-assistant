"""只调用临时目录中的命令替身。不会接触 Docker 服务、实际主机配置或网络。"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("bash") and os.name == "posix", "仅验证 Bash 运维流程")
class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="app upgrade ")
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.log = self.project / "sequence"
        for name in ("deploy", "data", "backend", "bin"):
            (self.project / name).mkdir()
        shutil.copyfile(ROOT / "deploy/update_app.sh", self.project / "deploy/update_app.sh")
        (self.project / "backend/.env").write_text("JWT_SECRET_KEY=local-only", encoding="utf-8")
        (self.project / "data/chat.db").write_bytes(b"synthetic")
        # 使用仅含模拟命令、Bash 和 dirname 的 PATH，避免调用主机命令。
        for name in ("bash", "dirname"):
            (self.project / "bin" / name).symlink_to(shutil.which(name))
        fake = self.project / "bin/docker"
        fake.write_text(
            '#!/bin/bash\n'
            'echo "$*" >> "$RECORD"\n'
            'if [[ -n "$FAIL" && "$*" == *"$FAIL"* ]]; then exit 9; fi\n',
            encoding="utf-8",
        )
        fake.chmod(0o700)
        (self.project / "deploy/backup_db.sh").write_text(
            'echo backup >> "$RECORD"\nif [[ "$FAIL" == backup ]]; then exit 5; fi\n', encoding="utf-8",
        )

    def simulate(self, *args, fail="", image="registry.invalid/app:test", address="example.invalid", success=True):
        self.log.write_text("")
        result = subprocess.run(
            [shutil.which("bash"), self.project / "deploy/update_app.sh", *args],
            env={"PATH": str(self.project / "bin"), "SITE_ADDRESS": address, "APP_IMAGE": image,
                 "FAIL": fail, "RECORD": str(self.log)},
            cwd=self.project.parent, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)
        self.assertNotIn("local-only", result.stdout + result.stderr)
        if not success:
            self.assertNotIn("已就绪", result.stdout)
        return [line.removeprefix("compose -f deploy/docker-compose.prod.yml ")
                for line in self.log.read_text().splitlines()]

    def test_pull_before_backup_then_health_before_restart(self):
        self.assertEqual(self.simulate(), [
            "config --quiet", "pull", "backup", "up -d --pull never --wait --wait-timeout 120", "restart caddy",
        ])
        self.assertEqual((self.project / "data/chat.db").read_bytes(), b"synthetic")
        (self.project / "data/chat.db").unlink()
        self.assertNotIn("backup", self.simulate())

    def test_local_explicit_tag_checks_both_images_and_never_pulls(self):
        self.assertEqual(self.simulate("--local"), [
            "config --quiet", "image inspect registry.invalid/app:test", "image inspect caddy:2-alpine",
            "backup", "up -d --pull never --wait --wait-timeout 120", "restart caddy",
        ])
        self.assertEqual(self.simulate("--local", image="", success=False), [])
        self.assertEqual(self.simulate(address="", success=False), [])
        self.assertEqual(self.simulate("--typo", success=False), [])
        self.assertEqual(self.simulate("--local", "--ignored", success=False), [])
        self.assertNotIn("backup", self.simulate("--local", fail="image inspect", success=False))

    def test_incomplete_database_does_not_start_with_empty_data(self):
        database = self.project / "data/chat.db"
        database.unlink()
        wal = database.with_name("chat.db-wal")
        wal.write_bytes(b"synthetic log")
        self.assertEqual(self.simulate(success=False), ["config --quiet", "pull"])
        self.assertEqual(wal.read_bytes(), b"synthetic log")
        wal.unlink()
        database.mkdir()
        self.assertEqual(self.simulate(success=False), ["config --quiet", "pull"])

    def test_stops_at_failure_and_never_cleans_other_images(self):
        for phase in ("config", "pull", "backup", "up -d", "restart caddy"):
            with self.subTest(phase=phase):
                commands = self.simulate(fail=phase, success=False)
                self.assertIn(phase, commands[-1])
                self.assertNotIn("prune", " ".join(commands))
                if phase in ("config", "pull", "backup"):
                    self.assertNotIn("up -d", " ".join(commands))
                if phase != "restart caddy":
                    self.assertNotIn("restart caddy", commands)
