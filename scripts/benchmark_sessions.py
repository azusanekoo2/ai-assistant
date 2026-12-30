"""在同一份临时数据库比较旧列表与分页首页的读取、JSON 字节和 Python 分配。"""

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
import session_listing


def seed(path, count):
    db.init_db(path)
    uid = db.create_user("benchmark", "unused", path)["id"]
    with db.get_conn(path) as conn:
        conn.executemany(
            """INSERT INTO sessions(id,user_id,title,pinned,created_at,updated_at)
               VALUES (?,?,?,?,?,?)""",
            ((f"item{i:08}", uid, f"巡检手册第 {i} 期变更记录", int(i % 20 == 0),
              "2026-01-01T00:00:00+00:00", f"2026-01-01T00:01:00.{i // 4:06}+00:00")
             for i in range(count)),
        )
        conn.executemany(
            """INSERT INTO messages(session_id,role,content,created_at) VALUES (?,?,?,?)""",
            ((f"item{i:08}", role, text, "2026-01-01T00:00:30+00:00")
             for i in range(count) for role, text in (
                 ("user", "核实维护时间和要求"), ("assistant", f"编号 {i} 安全记录。" + "先断电再检修。" * 20))),
        )
    return uid


def encoded_bytes(read):
    return len(json.dumps(read(), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def compare(count, limit, repeats, case, old, new):
    expected, actual = old()["sessions"], new()
    assert sorted(expected, key=lambda row: not row["pinned"])[:limit] == actual["sessions"]
    if not case:
        assert actual["latest"] == expected[0]
    assert bool(actual["next_cursor"]) == (len(expected) > limit)
    total = len(expected)
    del expected, actual
    samples = [[], []]
    reads = (old, new)
    for trial in range(repeats + 1):
        for index in (trial % 2, 1 - trial % 2):
            start = perf_counter()
            encoded_bytes(reads[index])
            if trial:
                samples[index].append(1000 * (perf_counter() - start))
    for i, read in enumerate(reads):
        gc.collect()
        tracemalloc.start()
        size = encoded_bytes(read)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        print(json.dumps({
            "sessions": count, "messages": count * 2, "search": case or "list", "total_matches": total,
            "limit": limit if i else None, "runs": repeats, "bytes": size,
            "median_ms": round(median(samples[i]), 2), "python_peak_mib": round(peak / 1024**2, 3),
        }), flush=True)


def run(count, limit, repeats):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "sessions.db"
        uid = seed(path, count)
        for case, term in (("", ""), ("common", "安全记录"), ("absent", "未命中标记")):
            def old():
                return {"sessions": db.search_sessions(uid, term, path) if term else db.list_sessions(uid, path)}

            def new():
                return session_listing.page(uid, query=term, limit=limit, db_path=path)

            compare(count, limit, repeats, case, old, new)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=int, default=10000)
    parser.add_argument("--limit", type=int, default=session_listing.PAGE_SIZE)
    parser.add_argument("--repeats", type=int, default=11)
    args = parser.parse_args()
    if min(args.sessions, args.limit, args.repeats) < 1 or args.limit > session_listing.MAX_PAGE:
        parser.error(f"参数需为正整数，每页最多 {session_listing.MAX_PAGE} 条")
    run(args.sessions, args.limit, args.repeats)
