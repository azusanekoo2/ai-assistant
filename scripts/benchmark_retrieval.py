"""离线检索基准。用固定的合成中文资料、模拟查询向量和独立的临时 SQLite。"""

import argparse
import asyncio
import gc
import importlib.util
from itertools import count
import json
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
import time
import tracemalloc
from unittest.mock import patch
import uuid

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def seed(db, rag, path, size, dims, keyword_only=False):
    db.init_db(path)
    uid = db.create_user("benchmark", "unused", path)["id"]
    rng = np.random.default_rng(202612)
    query = rng.standard_normal(0 if keyword_only else dims, dtype=np.float32)
    _, url, model = rag.get_embedding_config()
    text = (ROOT / "docs/sample-rag-handbook.md").read_text(encoding="utf-8").strip()
    ids = count(1)
    for start in range(0, size, 128):
        n = min(128, size - start)
        chunks = []
        vectors = rng.standard_normal((n, len(query)), dtype=np.float32)
        for j in range(n):
            i = j + start
            offset = (i * 421) % len(text)
            prefix = f"档案 {i:08d}\n"
            if i % 139 == 0:
                prefix += "ERR-E407 维修分机\n"
                vectors[j] += query * (0.5 + i % 7 / 10)
            chunks.append(prefix + (text + text)[offset:offset + 440])
        # 旧版去重提交还不识别 keyword_only。保留原参数路径用于混合检索基准。
        options = {"keyword_only": True} if keyword_only else {}
        job = rag.upload_index.Upload.prepare(uid, chunks, url, model, **options)
        with db.get_conn(path) as conn:
            job.claim(conn)
        # 固定文档顺序，保证两次测试时 RRF 的同分顺序一致。
        with patch.object(uuid, "uuid4", return_value=uuid.UUID(int=next(ids) << 80)):
            db.create_document_with_chunks(
                uid, f"sample-{start}.txt", sum(len(c.encode()) for c in chunks), "" if keyword_only else model,
                chunks, None if keyword_only else list(vectors), path, upload=job,
            )
    return uid, query.tolist(), model


async def compare_searches(rag, search, other_path, repeats):
    """交替先后次序，同一个 SQLite 库上比较两个兼容的 retrieval.py，每轮校验完整返回值。"""
    spec = importlib.util.spec_from_file_location("previous_retrieval", other_path)
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    versions = [(name, module, []) for name, module in (("before", previous), ("after", rag.retrieval))]
    reference = await search()
    assert reference
    for i in range(repeats + 1):
        for _, module, times in versions[::1 if i % 2 else -1]:
            with patch.object(rag, "retrieval", module):
                start = time.perf_counter()
                hits = await search()
                times.append(1000 * (time.perf_counter() - start))
                assert hits == reference, "排序、分数或来源发生变化"
    stats = {}
    for name, module, times in versions:
        with patch.object(rag, "retrieval", module):
            gc.collect()
            tracemalloc.start()
            try:
                assert await search() == reference
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            stats[name] = {
                "median_ms": round(median(times[1:]), 2),
                "peak_traced_mib": round(peak / (1024 ** 2), 2),
            }
    return stats, reference


async def benchmark(args):
    sys.path.insert(0, str(args.backend_dir.resolve()))
    import db
    import rag

    os.environ.update(
        EMBEDDING_API_KEY="offline", EMBEDDING_MODEL="synthetic",
        EMBEDDING_BASE_URL="https://example.invalid/", EMBEDDING_REVISION="",
    )
    for size in args.sizes:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "corpus.db"
            uid, vector, model = seed(db, rag, path, size, args.dimensions, args.keyword)

            async def embed(_texts):
                assert not args.keyword, "unexpected embedding request"
                return [vector], model

            async def search():
                if args.keyword:
                    hits, state = await rag.search_passages(uid, args.query, 8, db_path=path)
                    assert state == "not_requested"
                    return hits
                return await rag.hybrid_search(uid, args.query, db_path=path)

            with patch.object(rag, "embed_texts", embed):
                if args.compare_retrieval:
                    stats, top = await compare_searches(rag, search, args.compare_retrieval, args.repeats)
                    print(json.dumps({
                        "chunks": size, "dimensions": len(vector), "runs": args.repeats,
                        "query": args.query, **stats, "top": [h["content"].splitlines()[0].split()[-1] for h in top],
                    }), flush=True)
                    continue
                first = await search()
                assert first and len(first) <= (8 if args.keyword else 4)
                timings = []
                for _ in range(args.repeats):
                    t = time.perf_counter()
                    hits = await search()
                    timings.append(1000 * (time.perf_counter() - t))
                    assert hits == first
                gc.collect()
                tracemalloc.start()
                assert await search() == first
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
            print(json.dumps({
                "chunks": size, "dimensions": len(vector), "runs": args.repeats,
                "mode": "keyword" if args.keyword else "hybrid", "query": args.query,
                "median_ms": round(median(timings), 2),
                "peak_traced_mib": round(peak / (1024 ** 2), 2),
                "top": [h["content"].splitlines()[0].split()[-1] for h in first],
            }), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", default="ERR-E407 维修分机")
    parser.add_argument("--keyword", action="store_true", help="仅用本地关键词索引，返回前八条")
    parser.add_argument("--sizes", type=int, nargs="+", default=[32, 1000, 5000])
    parser.add_argument("--dimensions", type=int, default=3072)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--backend-dir", type=Path, default=ROOT / "backend")
    parser.add_argument("--compare-retrieval", type=Path, help="与指定的旧版 retrieval.py 在同一个临时库上交替对比")
    args = parser.parse_args()
    if min(*args.sizes, args.dimensions, args.repeats) < 1:
        parser.error("规模、维度和重复次数必须大于零")
    asyncio.run(benchmark(args))
