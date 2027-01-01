"""混合检索。保持原有的两路全局排名，只为最终命中的片段加载引用数据。"""

from heapq import nlargest
import math
import re

import numpy as np

import pdf_origin
from document_store import scope_clause
from storage import get_conn

RRF_K = 60
_WORD_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")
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


def _word_count(words, lowered):
    """先用子串定位核对英文词边界。首个命中位于长词内部时回退完整分词，以免漏掉后文。"""
    found = 0
    for word in words:
        start = lowered.find(word)
        if start < 0:
            continue
        end = start + len(word)
        if ((start and lowered[start - 1] in _WORD_CHARS)
                or (end < len(lowered) and lowered[end] in _WORD_CHARS)):
            return len(words.intersection(_WORD.findall(lowered)))
        found += 1
    return found


def _single_count(singles, text):
    """单字必须独立成段。连续汉字可整段跳过，重复较多时改为一次取出所有汉字段。"""
    found = checks = 0
    for char in singles:
        start = text.find(char)
        while start >= 0:
            checks += 1
            if checks > 8:
                # singles 只含单字，交集自然排除所有长段，无需为长段生成二元组。
                return len(singles.intersection(_HAN.findall(text)))
            end = _HAN.match(text, start).end()
            if end == start + 1 and (not start or not _HAN.fullmatch(text, start - 1, start)):
                found += 1
                break
            start = text.find(char, end)
    return found


def keyword_scorer(query):
    return _scorer(tokenize(query))


def _scorer(tokens):
    if not tokens:
        return lambda _: 0.0
    # 短查询直接检查汉字二元组，避免为每段正文创建数百个无关字符串。
    if len(tokens) > 64:
        return lambda text: len(tokens & tokenize(text)) / len(tokens)
    words = {t for t in tokens if t.isascii()}
    singles = {t for t in tokens if len(t) == 1}
    pairs = tokens - words - singles

    def score(text):
        count = sum(pair in text for pair in pairs)
        if singles:
            count += _single_count(singles, text)
        if words:
            count += _word_count(words, text.lower())
        return count / len(tokens)

    return score


def _cosine(blob, query, norm):
    if not norm or not isinstance(blob, (bytes, memoryview)) or len(blob) != query.nbytes:
        return None
    vector = np.frombuffer(blob, dtype=np.float32)
    # 一维连续 float32 的 L2 范数。与 linalg.norm 的点积、平方根及精度相同。
    length = float(np.sqrt(vector.dot(vector)))
    if not math.isfinite(length) or length <= 0:
        return None
    score = float(query.dot(vector) / (norm * length))
    return score if math.isfinite(score) else None


def _metrics(vec, keyword, score):
    result = {
        "vector_score": round(vec or 0.0, 4), "keyword_score": round(keyword, 4),
        "score": round(score, 4),
    }
    if vec is None:
        result["match_mode"] = "keyword"
    return result


def _keyword_top(rows, coverage, top_k):
    """只保留前 k 条。满分并列按原文顺序，已有 k 条满分时后续片段无法改变答案。"""
    def candidates():
        remaining = top_k
        for key, text, _ in rows:
            kw = coverage(text)
            if kw > 0:
                yield key, kw
            if kw == 1:
                remaining -= 1
                if not remaining:
                    return

    best = nlargest(top_k, candidates(), key=lambda item: item[1])
    return [
        (key, _metrics(None, kw, 1 / (RRF_K + rank)))
        for rank, (key, kw) in enumerate(best, 1)
    ]


def _rank(query, query_vector, rows, top_k):
    if top_k <= 0:
        return []
    tokens = tokenize(query)
    if not tokens and query_vector is None:
        return []
    coverage = _scorer(tokens)
    # 仅有关键词一路且相邻名次的 RRF 差严格大于四舍五入精度时，排序与覆盖率完全一致。
    # 更大的 k 仍使用原算法，以保留四位小数并列后的片段顺序。
    if query_vector is None and (RRF_K + top_k) * (RRF_K + top_k + 1) < 10000:
        return _keyword_top(rows, coverage, top_k)
    q = np.asarray(query_vector if query_vector is not None else [], dtype=np.float32)
    norm = float(np.linalg.norm(q)) if q.ndim == 1 else 0.0
    if not math.isfinite(norm):
        norm = 0.0
    # 用紧凑的数值列保存整数行号与双精度分数。无效向量标记为 NaN，不参与任何语义排名。
    scores = np.fromiter(
        ((key, _cosine(blob, q, norm), coverage(text)) for key, text, blob in rows),
        dtype=[("key", np.int64), ("vec", np.float64), ("kw", np.float64)],
    )
    return _fuse(scores, top_k)


def _add_ranks(fused, scores, count):
    """稳定排序保留原文顺序。负值升序使无效向量 NaN 或未命中关键词排在有效项之后。"""
    if not count:
        return
    order = np.argsort(-scores, kind="stable")[:count]
    rank = np.arange(RRF_K + 1, RRF_K + 1 + count, dtype=np.float64)
    np.reciprocal(rank, out=rank)
    fused[order] += rank


def _fuse(scores, top_k):
    vec = scores["vec"]
    kw = scores["kw"]
    fused = np.zeros(len(scores), dtype=np.float64)
    _add_ranks(fused, vec, np.count_nonzero(~np.isnan(vec)))
    _add_ranks(fused, kw, np.count_nonzero(kw))
    eligible = (kw > 0) | (vec >= 0.25)
    # 原版按 Python 的 round(..., 4) 排名，相同分数按片段顺序。先用未取整分的第 k
    # 大值排除不可能入选的项，所有可能舍入到边界的项都留到最后按原规则排序。
    if np.count_nonzero(eligible) > top_k:
        values = fused[eligible]
        values.partition(-top_k)
        cutoff = round(float(values[-top_k]), 4)
        # 取整误差至多半个末位，保留一整个末位的余量，最终仍由 Python round 判定。
        eligible &= fused >= cutoff - 1e-4
    candidates = np.flatnonzero(eligible)
    best = nlargest(top_k, candidates, key=lambda i: round(float(fused[i]), 4))
    results = []
    for i in best:
        value = float(vec[i])
        metrics = _metrics(None if math.isnan(value) else value, float(kw[i]), float(fused[i]))
        results.append((int(scores["key"][i]), metrics))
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
        params = (user_id, *(document_ids or []))
        embedding = "NULL"
        if query_vector is not None:
            embedding = """CASE WHEN c.doc_id IN (
                SELECT id FROM owned WHERE index_mode = 'hybrid' AND embedding_space = ? AND embedding_model = ?
            ) THEN c.embedding END"""
            params += (space, model)
        cursor = conn.execute(
            f"""WITH owned AS (
                   SELECT id, embedding_space, embedding_model, index_mode FROM documents d
                   WHERE d.user_id = ?{scope_clause(document_ids)}
               )
               SELECT c.id, c.content, {embedding}
               FROM doc_chunks c WHERE c.doc_id IN (SELECT id FROM owned)
               ORDER BY c.doc_id, c.chunk_index""",
            params,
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
        pdf_origin.annotate(conn, user_id, sources.values())
        return [{**sources[key], **metrics} for key, metrics in hits]
