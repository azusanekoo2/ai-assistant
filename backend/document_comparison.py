"""只读对比当前账号中两份资料的有序片段。正文仅返回当页，不读取向量。"""

from bisect import bisect_left
from collections import Counter, defaultdict
import hashlib
from itertools import chain, zip_longest

import pdf_origin
from document_store import verified_text
from storage import get_conn


# 只限制片段位置的候选配对数。两端和唯一片段仍会线性扫描，结果不会截掉原文。
MAX_MATCH_PAIRS = 80_000


def _anchors(left, right, start, end_a, end_b):
    """对共同片段位置求最长递增子序列。重复片段过多时仅以双方唯一片段为锚点。"""
    positions = defaultdict(list)
    for j in range(start, end_b):
        positions[right[j]].append(j)
    counts = Counter(left[i] for i in range(start, end_a))
    pairs = sum(n * len(positions.get(key, ())) for key, n in counts.items())
    simplified = pairs > MAX_MATCH_PAIRS
    tails = []
    links = []
    for i in range(start, end_a):
        digest = left[i]
        candidates = positions.get(digest, ())
        if simplified and (counts[digest] != 1 or len(candidates) != 1):
            continue
        # 倒序确保同一左侧片段不会在链条中重复使用。
        for j in reversed(candidates):
            k = bisect_left(tails, j)
            if k < len(tails) and tails[k] == j:
                continue
            node = (i, j, links[k - 1] if k else None)
            if k == len(tails):
                tails.append(j)
                links.append(node)
            else:
                tails[k], links[k] = j, node
    node = links[-1] if links else None
    result = []
    while node:
        i, j, node = node
        result.append((i, j))
    result.reverse()
    return result, simplified


def _rows(left, right, anchors):
    """跨锚点的变更按原次序配对，保留缺失的一侧。每边的编号都只使用一次。"""
    a = b = 0
    for next_a, next_b in chain(anchors, [(len(left), len(right))]):
        # 简化对齐时，仍要保留每个区间完全相同的头尾。
        while a < next_a and b < next_b and left[a] == right[b]:
            yield "equal", a + 1, b + 1
            a += 1
            b += 1
        end_a, end_b = next_a, next_b
        while end_a > a and end_b > b and left[end_a - 1] == right[end_b - 1]:
            end_a -= 1
            end_b -= 1
        for i, j in zip_longest(range(a, end_a), range(b, end_b)):
            if i is None:
                yield "added", None, j + 1
            elif j is None:
                yield "removed", i + 1, None
            else:
                yield "equal" if left[i] == right[j] else "changed", i + 1, j + 1
        for i, j in zip(range(end_a, next_a), range(end_b, next_b), strict=True):
            yield "equal", i + 1, j + 1
        if next_a < len(left):
            yield "equal", next_a + 1, next_b + 1
        a, b = next_a + 1, next_b + 1


def align(left, right):
    """先排除不变的头尾。大型同文档或只改一处的长文不会生成全量候选。"""
    start = 0
    end_a, end_b = len(left), len(right)
    while start < min(end_a, end_b) and left[start] == right[start]:
        start += 1
    while end_a > start and end_b > start and left[end_a - 1] == right[end_b - 1]:
        end_a -= 1
        end_b -= 1
    anchors, simplified = _anchors(left, right, start, end_a, end_b)
    return _rows(left, right, anchors), simplified


def _signatures(conn, user_id, doc):
    return [
        hashlib.sha256(content.encode("utf-8")).digest()
        for content in verified_text(conn, user_id, doc["id"], doc["chunk_count"])
    ]


def _snippets(conn, user_id, doc_id, indices):
    if not indices:
        return {}
    placeholders = ",".join("?" for _ in indices)
    rows = conn.execute(
        """SELECT c.chunk_index, c.content FROM doc_chunks c JOIN documents d ON c.doc_id = d.id
           WHERE d.user_id = ? AND d.id = ? AND c.chunk_index IN (""" + placeholders + ")",
        (user_id, doc_id, *indices),
    )
    items = {row["chunk_index"]: dict(row) for row in rows}
    pdf_origin.annotate(conn, user_id, items.values(), doc_id)
    return items


def compare(user_id, left_id, right_id, *, offset=0, limit=6, include_equal=False, db_path=None):
    """读取双方元信息、片段签名和有限页的正文，均在同一个 SQLite 快照内完成。"""
    if left_id == right_id:
        raise ValueError("请选择两份不同的资料")
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        docs = {r["id"]: dict(r) for r in conn.execute(
            """SELECT id, filename, created_at, chunk_count FROM documents
               WHERE user_id = ? AND id IN (?, ?)""", (user_id, left_id, right_id),
        )}
        if len(docs) != 2:
            return None
        left, right = docs[left_id], docs[right_id]
        rows, simplified = align(_signatures(conn, user_id, left), _signatures(conn, user_id, right))
        counts = dict(equal=0, changed=0, removed=0, added=0)
        page = []
        total = 0
        for kind, a, b in rows:
            counts[kind] += 1
            if not include_equal and kind == "equal":
                continue
            if offset <= total < offset + limit:
                page.append((kind, a, b))
            total += 1
        first = _snippets(conn, user_id, left_id, [a for _, a, _ in page if a is not None])
        second = _snippets(conn, user_id, right_id, [b for _, _, b in page if b is not None])
        return {
            "left": left, "right": right, "counts": counts, "simplified": simplified,
            "offset": offset, "total": total, "has_more": offset + limit < total,
            "rows": [{"kind": kind, "left": first.get(a), "right": second.get(b)} for kind, a, b in page],
        }
