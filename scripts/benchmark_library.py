"""比较资料库首页或对话目录工具改版前后的开销。在同一份临时库交替计时，不访问模型或用户数据。"""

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


def catalog(path, uid, count, limit):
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
    return encode


def tool(path, uid, count, limit):
    def encode(size):
        if size is None:
            rows = document_listing.list_documents(uid, db_path=path)
            lines = [f"- {doc['filename']}（共 {doc['chunk_count']} 个片段）" for doc in rows]
            return ("知识库中的文档列表：\n" + "\n".join(lines)).encode()
        page = document_listing.tool_page(uid, limit=size, db_path=path)
        return json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode()

    first = json.loads(encode(limit))
    assert first["total"] == count
    assert first["next_offset"] == (limit if count > limit else None)
    expected = document_listing.list_documents(uid, db_path=path)[:limit]
    assert first["documents"] == [{k: d[k] for k in ("filename", "chunk_count")} for d in expected]
    return encode


def compare(path, count, limit, runs, mode):
    uid = seed(path, count)
    encode = mode(path, uid, count, limit)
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
        print(json.dumps({"mode": mode.__name__, "documents": count, "limit": size, "runs": runs, "bytes": length,
                          "median_ms": round(median(times), 2), "python_peak_mib": round(peak / 1024**2, 3)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=int, default=10_000)
    parser.add_argument("--tool", action="store_true", help="比较 list_documents 给模型的目录结果")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--runs", type=int, default=11)
    args = parser.parse_args()
    maximum = document_listing.TOOL_PAGE if args.tool else document_listing.MAX_PAGE
    if args.limit is None:
        args.limit = document_listing.TOOL_PAGE if args.tool else document_listing.PAGE_SIZE
    if min(args.documents, args.limit, args.runs) < 1 or args.limit > maximum:
        parser.error(f"参数需为正整数，页大小不超过 {maximum}")
    with tempfile.TemporaryDirectory() as folder:
        compare(Path(folder) / "library.db", args.documents, args.limit, args.runs, tool if args.tool else catalog)
