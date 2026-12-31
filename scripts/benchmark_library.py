"""比较旧版完整知识库列表和新首页。在同一份临时库交替计时，不访问模型或用户数据。"""

import argparse
import gc
import json
from pathlib import Path
from statistics import median
import sys
import tempfile
from time import perf_counter
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db
import document_listing


def seed(path, count):
    db.init_db(path)
    user_id = db.create_user("reader", "unused", path)["id"]
    with db.get_conn(path) as conn:
        conn.executemany(
            """INSERT INTO documents(id,user_id,filename,file_size,chunk_count,embedding_model,index_mode,created_at)
               VALUES (?,?,?,10240,1,?,?,?)""",
            ((f"doc{i:09}", user_id, f"值班手册第{i}期.md", "offline" if i % 2 else "",
              "hybrid" if i % 2 else "keyword", f"2026-01-01T00:01:01.{i // 4:06}+00:00")
             for i in range(count)),
        )
        conn.executemany(
            """INSERT INTO doc_chunks(doc_id,chunk_index,content,embedding) VALUES (?,1,?,X'')""",
            ((f"doc{i:09}", f"本周巡检编号 {i}，核对电表。" * 10) for i in range(count)),
        )
    return user_id


def compare(path, count, limit, runs):
    uid = seed(path, count)

    def encode(size):
        result = document_listing.first_page(uid, size, path)
        return json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()

    full = json.loads(encode(None))
    page = json.loads(encode(limit))
    assert page["total"] == len(full["documents"]) == count
    assert page["documents"] == full["documents"][:limit]
    assert page["pending_uploads"] == full["pending_uploads"]
    if count > limit:
        following = document_listing.page(uid, db_path=path, limit=limit, cursor=page["next_cursor"])
        assert following["documents"] == full["documents"][limit:2 * limit]
    del full, page
    samples = {None: [], limit: []}
    for trial in range(runs + 1):
        for size in ((limit, None) if trial % 2 else (None, limit)):
            start = perf_counter()
            encode(size)
            if trial:
                samples[size].append(1000 * (perf_counter() - start))
    for size, times in samples.items():
        gc.collect()
        tracemalloc.start()
        length = len(encode(size))
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        print(json.dumps({"documents": count, "limit": size, "runs": runs, "bytes": length,
                          "median_ms": round(median(times), 2), "python_peak_mib": round(peak / 1024**2, 3)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=int, default=10_000)
    parser.add_argument("--limit", type=int, default=document_listing.PAGE_SIZE)
    parser.add_argument("--runs", type=int, default=11)
    args = parser.parse_args()
    if min(args.documents, args.limit, args.runs) < 1 or args.limit > document_listing.MAX_PAGE:
        parser.error(f"参数需为正整数，页大小不超过 {document_listing.MAX_PAGE}")
    with tempfile.TemporaryDirectory() as folder:
        compare(Path(folder) / "library.db", args.documents, args.limit, args.runs)
