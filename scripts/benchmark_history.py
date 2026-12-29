"""以同一条临时会话，比较完整消息与近期消息的读取和 JSON 编码。"""

import argparse
import json
from pathlib import Path
from statistics import median
import sys
import tempfile
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db


def seed(path, messages):
    db.init_db(path)
    uid = db.create_user("benchmark", "unused", path)["id"]
    sid = db.create_session(uid, db_path=path)["id"]
    text = "设备编号，交接时间与当日核对清单。" * 30
    sources = json.dumps([dict(content=text, chunk_index=n, filename="manual.md")
                          for n in range(3)], ensure_ascii=False)
    with db.get_conn(path) as conn:
        conn.executemany(
            """INSERT INTO messages(session_id,role,content,sources_json,created_at)
               SELECT id, ?, ?, ?, ? FROM sessions WHERE user_id = ? AND id = ?""",
            [("assistant" if i % 2 else "user", text if i % 2 else "今天要怎么操作",
              sources if i % 2 else None, "2026", uid, sid) for i in range(messages)],
        )
    return uid, sid


def run(messages, limit, repeats):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "history.db"
        uid, sid = seed(path, messages)
        for count in (None, limit):
            timings = []
            for _ in range(repeats + 1):
                start = perf_counter()
                page = db.message_page(uid, sid, db_path=path, limit=count)
                size = len(json.dumps(page, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
                timings.append(1000 * (perf_counter() - start))
                assert len(page["messages"]) == min(count or messages, messages)
                assert page["messages"][-1]["id"] == messages
                assert page["has_more"] == (count is not None and messages > count)
            print(json.dumps({
                "messages": messages, "limit": count, "runs": repeats, "bytes": size,
                "median_ms": round(median(timings[1:]), 2),
            }))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--messages", type=int, default=1000)
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--repeats", type=int, default=10)
    args = parser.parse_args()
    if min(args.messages, args.limit, args.repeats) < 1:
        parser.error("参数均需为正整数")
    run(args.messages, args.limit, args.repeats)
