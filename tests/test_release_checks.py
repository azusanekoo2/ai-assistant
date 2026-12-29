"""验证提交门禁、镜像模块清单和不调用付费服务的样例问答召回。"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import db
import rag


class ReleaseChecks(unittest.TestCase):
    def test_docker_runtime_copies_all_and_only_expected_backend_modules(self):
        text = (ROOT / "Dockerfile").read_text(encoding="utf-8").replace("\\\n", " ")
        lines = [line for line in text.splitlines() if line.startswith("COPY backend/")]
        copied = {p for line in lines for p in line.split()[1:-1]}
        expected = {"backend/" + path.name for path in (ROOT / "backend").glob("*.py")}
        self.assertEqual(copied, expected | {"backend/requirements.txt"})
        self.assertFalse(re.search(r"^COPY\s+(?:\.\s+|backend/?\s+)", text, re.MULTILINE))

    def test_size_check_uses_index_and_catches_oversized_files_on_clean_checkout(self):
        with tempfile.TemporaryDirectory() as folder:
            def git(*args):
                subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)

            def check(*args):
                return subprocess.run(
                    [sys.executable, ROOT / "scripts/check_file_size.py", *args], cwd=folder,
                    capture_output=True,
                ).returncode

            git("init")
            sample = Path(folder) / "带空格 的文件.py"
            sample.write_bytes(b"#" * (20 * 1024 + 1))
            git("add", "--", sample.name)
            sample.write_bytes(b"#")
            self.assertEqual(check(), 1)
            git("-c", "user.email=ci@example.invalid", "-c", "user.name=CI", "commit", "-m", "fixture")
            self.assertEqual(check(), 0)
            self.assertEqual(check("--all"), 1)
            git("add", "--", sample.name)
            self.assertEqual(check("--all"), 0)

    def test_eval_import_does_not_initialize_a_business_db(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "unused.db"
            env = dict(os.environ, DB_PATH=str(path), PYTHON_DOTENV_DISABLED="1")
            subprocess.run(
                [sys.executable, "-c", "from evals.run_eval import generate_markdown_report, TOP_K; assert TOP_K == 4"],
                env=env, cwd=ROOT, check=True, capture_output=True,
            )
            self.assertFalse(path.exists())


class OfflineEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_golden_evidence_found_in_keyword_fallback(self):
        # 只衡量离线词面召回，不对答案、模型路由或语义能力作判断。
        with patch.dict(os.environ, PYTHON_DOTENV_DISABLED="1"):
            from evals.run_eval import DATASET_PATH, HANDBOOK_PATH, TOP_K, score_retrieval_case

        cases = [c for c in json.loads(DATASET_PATH.read_text(encoding="utf-8"))
                 if c["category"] in ("exact", "semantic") and c.get("expected_evidence")]
        self.assertEqual(len(cases), 16)
        with tempfile.TemporaryDirectory() as folder, patch.object(rag, "embed_texts") as embed:
            path = Path(folder) / "evidence.db"
            db.init_db(path)
            owner = db.create_user("test", "unused", path)["id"]
            text = rag.extract_text(HANDBOOK_PATH.name, HANDBOOK_PATH.read_bytes())
            chunks = rag.split_text(text)
            db.create_document_with_chunks(owner, HANDBOOK_PATH.name, len(text.encode()), "unknown",
                                           chunks, [[1.0]] * len(chunks), db_path=path)
            for case in cases:
                with self.subTest(case=case["id"]):
                    hits = await rag.hybrid_search(owner, case["question"], TOP_K, path)
                    self.assertTrue(all(item["match_mode"] == "keyword" for item in hits))
                    score = score_retrieval_case(hits, case["expected_evidence"])
                    self.assertEqual(score["hit_at_4"], 1)
            embed.assert_not_awaited()
