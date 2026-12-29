"""混合检索。保持原有的两路全局排名，只为最终命中的片段加载引用数据。"""

from heapq import nlargest
import math
import re

import numpy as np

from document_store import scope_clause
from storage import get_conn

RRF_K = 60
_WORD = re.compile(r"[a-z0-9_]{2,}")
_HAN = re.compile(r"[\u4e00-\u9fff]+")


def tokenize(text: str) -> set[str]:
    """英文/数字词和连续汉字的 2-gram，单独的汉字记为单字词。"""
    tokens = set(_WORD.findall(text.lower()))
    for seg in _HAN.findall(text):
        if len(seg) == 1:
            tokens.add(seg)
        else:
            tokens.update(seg[i:i + 2] for i in range(len(seg) - 1))
    return tokens


def keyword_scorer(query):
    tokens = tokenize(query)
    if not tokens:
        return lambda _: 0.0
    # 短查询直接检查汉字二元组，避免为每段正文创建数百个无关字符串。
    # 含独立汉字的查询必须完整分词，以保留原有的单字边界。
    if len(tokens) > 64 or any(len(t) == 1 for t in tokens):
        return lambda text: len(tokens & tokenize(text)) / len(tokens)
    words = {t for t in tokens if t.isascii()}
    pairs = tokens - words

    def score(text):
        count = sum(pair in text for pair in pairs)
        if words:
            lowered = text.lower()
            if any(word in lowered for word in words):
                count += len(words.intersection(_WORD.findall(lowered)))
        return count / len(tokens)

    return score


def _cosine(blob, query, norm):
    if not norm or not isinstance(blob, (bytes, memoryview)) or len(blob) != query.nbytes:
        return None
    vector = np.frombuffer(blob, dtype=np.float32)
    length = float(np.linalg.norm(vector))
    if not math.isfinite(length) or length <= 0:
        return None
    score = float(np.dot(query, vector) / (norm * length))
    return score if math.isfinite(score) else None


def _rank(query, query_vector, rows, top_k):
    if top_k <= 0:
        return []
    q = np.asarray(query_vector if query_vector is not None else [], dtype=np.float32)
    norm = float(np.linalg.norm(q)) if q.ndim == 1 else 0.0
    if not math.isfinite(norm):
        norm = 0.0
    coverage = keyword_scorer(query)
    scores = [(key, _cosine(blob, q, norm), coverage(text)) for key, text, blob in rows]

    # 不兼容、损坏或缺失的向量没有语义排名，不能凭 0 分挤进向量通道。
    vector_order = sorted(
        (i for i, (_, vec, _) in enumerate(scores) if vec is not None),
        key=lambda i: scores[i][1], reverse=True,
    )
    keyword_order = sorted(
        (i for i, (_, _, kw) in enumerate(scores) if kw > 0),
        key=lambda i: scores[i][2], reverse=True,
    )
    fused = [0.0] * len(scores)
    for order in (vector_order, keyword_order):
        for rank, i in enumerate(order, 1):
            fused[i] += 1 / (RRF_K + rank)

    # 保留原版的四位小数和稳定同分顺序。仅在两路都未命中时过滤噪声。
    candidates = (
        i for i, (_, vec, kw) in enumerate(scores)
        if kw > 0 or (vec is not None and vec >= 0.25)
    )
    best = nlargest(top_k, candidates, key=lambda i: round(fused[i], 4))
    results = []
    for i in best:
        key, vec, kw = scores[i]
        metrics = {
            "vector_score": round(vec or 0.0, 4), "keyword_score": round(kw, 4),
            "score": round(fused[i], 4),
        }
        if vec is None:
            metrics["match_mode"] = "keyword"
        results.append((key, metrics))
    return results


def rank_chunks_hybrid(query, query_vector, all_chunks, top_k=4):
    """为离线评测保留原有内存接口，与线上检索共用同一排序实现。"""
    rows = ((i, c["content"], c["embedding"]) for i, c in enumerate(all_chunks))
    results = []
    for index, metrics in _rank(query, query_vector, rows, top_k):
        chunk = all_chunks[index]
        results.append({
            "doc_id": chunk["doc_id"], "filename": chunk["filename"],
            "chunk_index": chunk["chunk_index"], "content": chunk["content"], **metrics,
        })
    return results


def search(user_id, query, query_vector, space, model, top_k, db_path=None, document_ids=None):
    """一次读快照内流式打分并回查 Top-K。网络等待发生在事务外。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        # 先筛选本人的文档 ID，再按 (doc_id, chunk_index) 索引读取。
        # 直接把 BLOB 加入 JOIN ... ORDER BY 会让 SQLite 为大文档建立临时排序表。
        cursor = conn.execute(
            f"""WITH owned AS (
                   SELECT id, embedding_space, embedding_model, index_mode FROM documents d
                   WHERE d.user_id = ?{scope_clause(document_ids)}
               )
               SELECT c.id, c.content,
                      CASE WHEN c.doc_id IN (
                          SELECT id FROM owned WHERE index_mode = 'hybrid' AND embedding_space = ? AND embedding_model = ?
                      ) THEN c.embedding END
               FROM doc_chunks c WHERE c.doc_id IN (SELECT id FROM owned)
               ORDER BY c.doc_id, c.chunk_index""",
            (user_id, *(document_ids or []), space if query_vector is not None else None, model),
        )
        hits = _rank(query, query_vector, cursor, top_k)
        if not hits:
            return []
        placeholders = ",".join("?" for _ in hits)
        rows = conn.execute(
            f"""SELECT c.id, d.id AS doc_id, d.filename, c.chunk_index, c.content
                FROM documents d JOIN doc_chunks c ON d.id = c.doc_id
                WHERE d.user_id = ?{scope_clause(document_ids)} AND c.id IN ({placeholders})""",
            (user_id, *(document_ids or []), *(key for key, _ in hits)),
        )
        sources = {row["id"]: dict(row) for row in rows}
        for source in sources.values():
            source.pop("id")
        return [{**sources[key], **metrics} for key, metrics in hits]
