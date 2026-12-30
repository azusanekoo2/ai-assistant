"""在临时数据库测量生成长对话下载的耗时、字节与 Python 分配，不含网络和客户端。"""

import argparse
import gc
import json
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter
import tracemalloc

from benchmark_history import seed
import session_export


def run(messages, repeats):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "history.db"
        owner, sid = seed(path, messages)
        for fmt, include in (("txt", False), ("json", False), ("json", True)):
            timings = []
            for trial in range(repeats + 2):
                track = trial == repeats + 1
                if track:
                    gc.collect()
                    tracemalloc.start()
                start = perf_counter()
                response = session_export.prepare(
                    owner, sid, revision=1, fmt=fmt, include_sources=include, db_path=path,
                )
                elapsed = 1000 * (perf_counter() - start)
                with response._file as output:
                    if track:
                        peak = tracemalloc.get_traced_memory()[1]
                        tracemalloc.stop()
                    else:
                        timings.append(elapsed)
                    size = output.seek(0, 2)
                    assert size == int(response.headers["content-length"])
                    if trial == 0 and fmt == "json":
                        output.seek(0)
                        data = json.load(output)
                        assert len(data["messages"]) == messages
                        assert all(("sources" in m) == include for m in data["messages"] if m["role"] == "assistant")
                        del data
            print(json.dumps({
                "messages": messages, "format": fmt, "include_sources": include,
                "runs": repeats, "bytes": size, "median_ms": round(median(timings[1:]), 2),
                "python_peak_mib": round(peak / 1024**2, 2),
            }), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--messages", type=int, default=10000)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    if min(args.messages, args.repeats) < 1:
        parser.error("参数均需为正整数")
    run(args.messages, args.repeats)
