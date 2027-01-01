"""临时资料库查重基准。与先前的 document_store.py 比较完整分组、SELECT 次数和中位耗时。"""

import argparse
from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
from statistics import median
import sys
import tempfile
from time import perf_counter
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db
import document_store
from benchmark_library import seed


def prepare(path, documents, chunks, duplicates):
    user = seed(path, documents)
    with db.get_conn(path) as conn:
        if chunks > 1:
            conn.execute("UPDATE documents SET chunk_count = ? WHERE user_id = ?", (chunks, user))
            conn.executemany(
                "INSERT INTO doc_chunks(doc_id,chunk_index,content,embedding) VALUES (?,?,?,X'')",
                ((f"doc{i:09}", j, "检查线路和备用件。" * 12)
                 for i in range(documents) for j in range(2, chunks + 1)),
            )
        if duplicates:
            # 每三份文档正文一致，模拟旧库和不同模型版本的重复内容。
            conn.execute(
                """UPDATE doc_chunks SET content = ? || (CAST(substr(doc_id, 4) AS INTEGER) / 3)
                   WHERE chunk_index = 1 AND doc_id IN (SELECT id FROM documents WHERE user_id = ?)""",
                ("重复资料巡检手册。" * 12, user),
            )
    return user


def measure_calls(module, user, path, expected):
    calls = 0

    def count(statement):
        nonlocal calls
        if statement.lstrip().upper().startswith("SELECT"):
            calls += 1

    with db.get_conn(path) as conn, patch.object(module, "get_conn", return_value=nullcontext(conn)):
        conn.set_trace_callback(count)
        assert module.duplicate_groups(user, path) == expected
    return calls


def benchmark(previous, path, documents, chunks, duplicates, runs):
    user = prepare(path, documents, chunks, duplicates)
    expected = previous.duplicate_groups(user, path)
    assert expected["skipped"] == 0
    assert len(expected["groups"]) == ((documents + 1) // 3 if duplicates else 0)
    versions = [("before", previous, []), ("after", document_store, [])]
    for n in range(runs + 1):
        for _, module, timings in versions[::1 if n % 2 else -1]:
            start = perf_counter()
            actual = module.duplicate_groups(user, path)
            timings.append(1000 * (perf_counter() - start))
            assert actual == expected
    result = {"documents": documents, "chunks_each": chunks, "groups": len(expected["groups"]), "runs": runs}
    for name, module, timings in versions:
        result[name] = {"median_ms": round(median(timings[1:]), 2),
                        "selects": measure_calls(module, user, path, expected)}
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True, help="用于对比的旧版 document_store.py")
    parser.add_argument("--documents", type=int, default=3000)
    parser.add_argument("--runs", type=int, default=11)
    options = parser.parse_args()
    if options.documents < 3 or options.runs < 1:
        parser.error("至少三份文档、一次测量")
    spec = importlib.util.spec_from_file_location("previous_document_store", options.previous)
    earlier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(earlier)
    for count in (1, 2, 5):
        for has_duplicates in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                benchmark(earlier, Path(directory) / "scan.sqlite", options.documents, count, has_duplicates, options.runs)
