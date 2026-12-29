"""通过 spawn 启动独立解释器，验证共享 SQLite 协调，完全离线。"""

import asyncio
import multiprocessing
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db
import rag


def _upload(barrier, user, path, calls, results, index):
    async def embed(texts):
        with calls.get_lock():
            calls.value += 1
        await asyncio.sleep(0.25)
        return [[1.0, 2.0] for _ in texts], rag.get_embedding_config()[2]

    with patch.object(rag, "embed_texts", embed):
        barrier.wait(timeout=30)
        doc = asyncio.run(rag.ingest_document(user, f"{index}.md", b"parallel", path))
        results.put(doc)


class ConcurrentProcessTests(unittest.TestCase):
    def test_four_processes_one_embedding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "shared.sqlite"
            db.init_db(path)
            user = db.create_user("parallel", "hash", path)["id"]
            ctx = multiprocessing.get_context("spawn")
            count = 4
            barrier, calls, results = ctx.Barrier(count), ctx.Value("i", 0), ctx.Queue()
            processes = []
            try:
                for i in range(count):
                    p = ctx.Process(target=_upload, args=(barrier, user, path, calls, results, i))
                    p.start()
                    processes.append(p)
                docs = [results.get(timeout=45) for _ in processes]
                for p in processes:
                    p.join(timeout=10)
                    self.assertEqual(p.exitcode, 0)
            finally:
                for p in processes:
                    if p.is_alive():
                        p.terminate()
                    p.join(timeout=5)
                    p.close()
                results.close()
                results.join_thread()
            self.assertEqual(calls.value, 1)
            self.assertEqual(sum(doc["reused"] for doc in docs), count - 1)
            self.assertEqual(len({doc["id"] for doc in docs}), 1)
            self.assertEqual(len({doc["filename"] for doc in docs}), 1)
            self.assertEqual(len(db.list_documents(user, path)), 1)
            self.assertEqual(len(db.get_all_chunks(user, path)), 1)
