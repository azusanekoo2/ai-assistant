"""测量生成长对话或大量收藏下载的耗时、字节与 Python 分配，不含网络和客户端。"""

import argparse
import gc
import json
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter
import tracemalloc

from benchmark_history import seed
from benchmark_library import seed as seed_library
import bookmark_export
import db
import session_export


def measure(make_file, verify, repeats, **options):
    timings = []
    for trial in range(repeats + 2):
        track = trial == repeats + 1
        if track:
            gc.collect()
            tracemalloc.start()
        start = perf_counter()
        response = make_file()
        elapsed = 1000 * (perf_counter() - start)
        with response._file as output:
            if track:
                peak = tracemalloc.get_traced_memory()[1]
                tracemalloc.stop()
            else:
                timings.append(elapsed)
            size = output.seek(0, 2)
            assert size == int(response.headers["content-length"])
            if trial == 0 and options["format"] == "json":
                output.seek(0)
                verify(json.load(output))
    print(json.dumps({
        **options, "runs": repeats, "bytes": size, "median_ms": round(median(timings[1:]), 2),
        "python_peak_mib": round(peak / 1024**2, 2),
    }), flush=True)


def run(messages, repeats):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "history.db"
        owner, sid = seed(path, messages)
        for fmt, include in (("txt", False), ("json", False), ("json", True)):
            def prepare():
                return session_export.prepare(
                    owner, sid, revision=1, fmt=fmt, include_sources=include, db_path=path,
                )

            def verify(data):
                rows = data["messages"]
                assert len(rows) == messages
                assert all(("sources" in m) == include for m in rows if m["role"] == "assistant")

            measure(prepare, verify, repeats, messages=messages, format=fmt, include_sources=include)


def run_bookmarks(count, repeats):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "bookmarks.db"
        owner = seed_library(path, count)
        with db.get_conn(path) as conn:
            conn.execute(
                """INSERT INTO document_bookmarks(user_id,id,doc_id,chunk_id,note,created_at,updated_at)
                   SELECT d.user_id, 'test-' || c.id, d.id, c.id, ?, d.created_at, d.created_at
                   FROM documents d JOIN doc_chunks c ON c.doc_id = d.id WHERE d.user_id = ?""",
                ("请在本周完成复核并记录结果。" * 10, owner),
            )
        info = bookmark_export.preview(owner, db_path=path)
        assert info["total"] == info["document_count"] == info["note_count"] == count
        for content, notes in ((False, False), (True, False), (True, True)):
            def prepare():
                return bookmark_export.prepare(
                    owner, plan_id=info["plan_id"], format="json", db_path=path,
                    include_content=content, include_notes=notes,
                )

            def verify(data):
                rows = data["bookmarks"]
                assert len(rows) == count
                assert all(("note" in item) == notes and ("content" in item) == content for item in rows)
                assert all("doc_id" not in item and "id" not in item for item in rows)

            measure(prepare, verify, repeats, bookmarks=count, format="json",
                    include_content=content, include_notes=notes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--messages", type=int, default=10000)
    source.add_argument("--bookmarks", type=int, help="每份模拟资料生成一条带备注的收藏")
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    if min(args.messages, args.repeats) < 1 or (args.bookmarks is not None and args.bookmarks < 1):
        parser.error("参数均需为正整数")
    if args.bookmarks is not None:
        run_bookmarks(args.bookmarks, args.repeats)
    else:
        run(args.messages, args.repeats)
