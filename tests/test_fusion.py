"""用独立的双路全排序检验检索优化，比较完整编号、分数、降级标记与同分顺序。"""

import math
from pathlib import Path
import random
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import retrieval


def _original_cosine(query, blob):
    if not isinstance(blob, (bytes, memoryview)) or len(blob) != query.nbytes:
        return None
    vector = np.frombuffer(blob, dtype=np.float32)
    norm = float(np.linalg.norm(query)) * float(np.linalg.norm(vector))
    if norm == 0 or not math.isfinite(norm):
        return None
    score = float(np.dot(query, vector) / norm)
    return score if math.isfinite(score) else None


def reference(query, vector, rows, k):
    q = np.asarray(vector if vector is not None else [], dtype=np.float32)
    tokens = retrieval.tokenize(query)
    semantic = [_original_cosine(q, blob) for _, _, blob in rows]
    lexical = [len(tokens.intersection(retrieval.tokenize(text))) / len(tokens) if tokens else 0.0
               for _, text, _ in rows]
    ids = range(len(rows))
    scores = [0.0] * len(rows)
    for ranks in (
        sorted((i for i in ids if semantic[i] is not None), key=semantic.__getitem__, reverse=True),
        sorted((i for i in ids if lexical[i] > 0), key=lexical.__getitem__, reverse=True),
    ):
        for rank, i in enumerate(ranks, 1):
            scores[i] += 1 / (60 + rank)
    hits = []
    for i in ids:
        if lexical[i] > 0 or (semantic[i] is not None and semantic[i] >= 0.25):
            info = {
                "vector_score": round(semantic[i] or 0.0, 4),
                "keyword_score": round(lexical[i], 4), "score": round(scores[i], 4),
            }
            if semantic[i] is None:
                info["match_mode"] = "keyword"
            hits.append((rows[i][0], info))
    return sorted(hits, key=lambda hit: hit[1]["score"], reverse=True)[:k]


class RankingTests(unittest.TestCase):
    def test_compact_scores_match_two_complete_rankings_across_mixed_rows(self):
        rng = random.Random(3328)
        vectors = np.random.default_rng(9127)
        words = ["设备", "供应商", "测试", "请假", "轮班", "ERR-E407", "12", "a_3", "字", "?", "操作步骤"]
        line = lambda: " ".join(rng.choices(words, k=rng.randrange(10)))
        for case in range(350):
            dims = rng.choice((1, 2, 3, 7, 8, 33, 65, 257))
            vector = vectors.standard_normal(dims, dtype=np.float32)
            choices = [
                None, b"wrong", bytes(dims * 4), vector.tobytes(), (-vector).tobytes(),
                np.ones(dims, dtype=np.float32).tobytes(),
                np.full(dims, np.nan, dtype=np.float32).tobytes(),
            ]
            rows = []
            for pos in range(rng.randrange(210)):
                blob = (rng.choice(choices) if rng.random() < .65
                        else vectors.standard_normal(dims, dtype=np.float32).tobytes())
                rows.append((2**63 - 1 - pos, line(), blob))
            k = rng.choice([1, 2, 4, 8, 39, 40, 47, 53, 100, 180, 400])
            query = line()
            if case % 10 == 0:
                vector = None
            expected = reference(query, vector, rows, k)
            self.assertEqual(retrieval._rank(query, vector, iter(rows), k), expected, f"case {case}")

    def test_rounded_tie_can_replace_raw_kth_item_in_original_order(self):
        rows = [(0, "维修", None)] + [(i, "维修 清单", None) for i in range(1, 48)]
        # 第 48 名原始分低于第 47 名，但两者保留四位时同为 0.0093。
        hits = retrieval._rank("维修 清单", None, iter(rows), 47)
        self.assertEqual(hits[-1][0], 0)
        self.assertEqual(hits, reference("维修 清单", None, rows, 47))

    def test_rounding_must_follow_python_not_numpy(self):
        rows = [(i, "清单", None) for i in range(760)]
        hits = retrieval._rank("清单", None, iter(rows), len(rows))
        self.assertEqual(hits[99][1]["score"], 0.0063)
        self.assertEqual(hits[739][1]["score"], 0.0013)
        self.assertEqual(hits, reference("清单", None, rows, len(rows)))

    def test_invalid_values_do_not_consume_ranks_and_return_types_are_native(self):
        values = [(0, 0), (np.inf, 0), (np.nan, 0), (1, 0), (-1, 0), (0, 1)]
        rows = [(i, "查询", memoryview(np.array(v, dtype=np.float32).tobytes())) for i, v in enumerate(values)]
        rows.extend([(9, "查询", None), (10, "查询", b"wrong size")])
        hits = retrieval._rank("查询", [1., 0.], iter(rows), 10)
        self.assertEqual(hits, reference("查询", [1., 0.], rows, 10))
        for key, metrics in hits:
            self.assertIs(type(key), int)
            self.assertIs(type(metrics["score"]), float)
            self.assertIs(type(metrics["vector_score"]), float)
        self.assertEqual(retrieval._rank("查询", [1., 0.], [], 3), [])
        self.assertEqual(retrieval._rank("查询", [1., 0.], rows, 0), [])
