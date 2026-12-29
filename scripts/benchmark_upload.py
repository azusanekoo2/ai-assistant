"""离线入库基准。包含解析、认领、SDK 返回值转换、进度和 SQLite 提交，不包含网络耗时。"""

import argparse
import asyncio
import gc
import json
import math
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
import time
import tracemalloc
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class LocalClient:
    def __init__(self, dimensions):
        self.embeddings = self
        self.calls = 0
        # 复用响应模板，仅测入库代码的额外分配。
        self.values = [float((i % 97) + 1) for i in range(dimensions)]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def create(self, *, model, input):
        self.calls += 1
        return SimpleNamespace(data=[
            SimpleNamespace(index=i, embedding=self.values) for i in reversed(range(len(input)))
        ])


async def benchmark(args):
    sys.path.insert(0, str(args.backend_dir.resolve()))
    import db
    import rag

    os.environ.update(
        EMBEDDING_API_KEY="offline", EMBEDDING_MODEL="synthetic",
        EMBEDDING_BASE_URL="https://example.invalid/", EMBEDDING_REVISION="",
    )
    for n in args.sizes:
        raw = b"x" * (rag.CHUNK_SIZE + (n - 1) * (rag.CHUNK_SIZE - rag.CHUNK_OVERLAP))
        timings = []
        for index in range(args.repeats + 1):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "ingest.db"
                db.init_db(path)
                uid = db.create_user("benchmark", "unused", path)["id"]
                client = LocalClient(args.dimensions)
                with patch.object(rag, "AsyncOpenAI", return_value=client):
                    gc.collect()
                    if index == args.repeats:
                        tracemalloc.start()
                    t = time.perf_counter()
                    doc = await rag.ingest_document(uid, "manual.txt", raw, path)
                    elapsed = 1000 * (time.perf_counter() - t)
                    if index == args.repeats:
                        _, peak = tracemalloc.get_traced_memory()
                        tracemalloc.stop()
                    else:
                        timings.append(elapsed)
                    assert not doc["reused"] and doc["chunk_count"] == n
                    copy = await rag.ingest_document(uid, "renamed.md", raw, path)
                    assert copy["reused"] and copy["id"] == doc["id"]
                    assert client.calls == math.ceil(n / rag.EMBED_BATCH_SIZE)
                with db.get_conn(path) as conn:
                    row = conn.execute(
                        """SELECT COUNT(*),SUM(length(c.embedding)) FROM doc_chunks c
                           JOIN documents d ON d.id=c.doc_id WHERE d.user_id=?""", (uid,)
                    ).fetchone()
                    assert tuple(row) == (n, n * args.dimensions * 4)
        print(json.dumps({
            "chunks": n, "dimensions": args.dimensions, "runs": len(timings), "batches": client.calls,
            "median_ms": round(median(timings), 2), "peak_traced_mib": round(peak / (1024 ** 2), 2),
            "verified_bytes": row[1],
        }), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[32, 1000, 5000])
    parser.add_argument("--dimensions", type=int, default=3072)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--backend-dir", type=Path, default=ROOT / "backend")
    asyncio.run(benchmark(parser.parse_args()))
