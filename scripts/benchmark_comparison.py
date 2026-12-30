"""测量文档片段对比首次打开的读取、对齐、JSON 和 Python 峰值分配，使用临时合成资料。"""

import argparse
import json
from pathlib import Path
from statistics import median
import sys
import tempfile
from time import perf_counter
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db
from document_comparison import compare


def run(count, repeated, repeats):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "comparison.db"
        db.init_db(path)
        uid = db.create_user("comparison", "unused", path)["id"]
        changed = set(range(0, count, 50)) | {count - 1}
        docs = []
        for side in ("a", "b"):
            chunks = [f"{0 if repeated else n:08d}" + "资料" * 246 for n in range(count)]
            for n in changed:
                chunks[n] = side + chunks[n][1:]
            docs.append(db.create_document_with_chunks(
                uid, f"{side}.txt", 0, "offline", chunks, [[1., 2.]] * len(chunks), path,
            )["id"])

        def first_page():
            data = compare(uid, *docs, db_path=path)
            stats = data["counts"]
            assert data["simplified"] == repeated
            assert stats["changed"] == len(changed) and stats["added"] == stats["removed"] == 0
            return len(json.dumps(data, ensure_ascii=False).encode())

        first_page()
        timings = []
        for _ in range(repeats):
            start = perf_counter()
            size = first_page()
            timings.append(perf_counter() - start)
        tracemalloc.start()
        first_page()
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        print(json.dumps({
            "chunks_per_doc": count, "repeated": repeated, "repeats": repeats,
            "median_ms": round(median(timings) * 1000, 2), "peak_mib": round(peak / 2**20, 2),
            "json_bytes": size,
        }))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=10000)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    if args.count < 500 or args.repeats < 1:
        parser.error("请至少测试 500 段，并指定至少一次测量")
    for repeated in (False, True):
        run(args.count, repeated, args.repeats)
