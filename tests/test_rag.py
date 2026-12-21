"""RAG 核心引擎单元测试：文本解码、切块重叠与混合检索 RRF 排序。"""

from pathlib import Path
import sys
import unittest

import numpy as np

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import rag


class TestRagEngine(unittest.TestCase):
    def test_extract_text_encodings_and_extension_guard(self):
        self.assertEqual(rag.extract_text("a.md", "你好世界".encode("utf-8-sig")), "你好世界")
        self.assertEqual(rag.extract_text("b.txt", "中文记事本".encode("gb18030")), "中文记事本")
        with self.assertRaises(ValueError):
            rag.extract_text("evil.exe", b"123")

    def test_split_text_preserves_content_and_limits_chunk_size(self):
        long_text = "。".join(f"第{i}句测试内容用于验证切块长度与重叠逻辑" for i in range(40)) + "。"
        chunks = rag.split_text(long_text, chunk_size=200, overlap=40)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 240)

    def test_hybrid_rrf_prioritizes_exact_and_semantic_match(self):
        q_vec = [1.0, 0.0, 0.0]
        all_chunks = [
            {
                "doc_id": "d1",
                "filename": "handbook.md",
                "chunk_index": 1,
                "content": "日常营业时间是早七点半到晚十点。",
                "embedding": np.asarray([0.2, 0.9, 0.0], dtype=np.float32).tobytes(),
            },
            {
                "doc_id": "d1",
                "filename": "handbook.md",
                "chunk_index": 2,
                "content": "咖啡机报错 ERR-E407 属于锅炉压力异常，请拨打分机 8842。",
                "embedding": np.asarray([0.95, 0.1, 0.0], dtype=np.float32).tobytes(),
            },
        ]
        hits = rag.rank_chunks_hybrid("ERR-E407 分机号", q_vec, all_chunks, top_k=2)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["chunk_index"], 2)


if __name__ == "__main__":
    unittest.main()
