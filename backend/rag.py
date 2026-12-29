"""RAG 核心引擎（阶段 3：文档解析 → 智能切块 → Gemini 向量化 → 混合检索 RRF）。

不套重型黑盒框架，用清晰直白的 Python + NumPy 完整呈现 RAG 的每一个底层步骤：
1. extract_text：提取 .txt / .md / .pdf 纯文本
2. split_text：按段落与句子切分并保留上下文重叠（Overlap）
3. embed_texts：调用 OpenAI 兼容 Embedding API（默认 Gemini）分批生成向量
4. hybrid_search：向量余弦相似度 + 关键词匹配 + RRF 倒数排名融合
"""

import asyncio
import io
import os
import re
from pathlib import Path

import numpy as np
from openai import AsyncOpenAI
from pypdf import PdfReader

import db
import upload_index

ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf"}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 单文件上限 10 MB
CHUNK_SIZE = 500
CHUNK_OVERLAP = 80
EMBED_BATCH_SIZE = 32  # 单次向量化请求最大条数，防止长文档超限
RRF_K = 60  # RRF 融合平滑常数（工业界标准默认 60）


def get_embedding_config() -> tuple[str, str, str]:
    """读取 Embedding 环境变量配置。"""
    api_key = os.getenv("EMBEDDING_API_KEY", "").strip()
    base_url = os.getenv(
        "EMBEDDING_BASE_URL",
        "https://generativelanguage.googleapis.com/v1beta/openai/",
    ).strip()
    model = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001").strip()
    return api_key, base_url, model


def is_embedding_configured() -> bool:
    """检查是否已填入真实的 Embedding API Key。"""
    api_key, _, _ = get_embedding_config()
    return bool(api_key) and ("请替换" not in api_key)


# ==================== 第 1 步：文件解析 ====================


def extract_text(filename: str, raw_bytes: bytes) -> str:
    """从上传的文件字节中提取纯文本，支持 .txt / .md / .pdf。"""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"暂不支持 {ext or '未知'} 格式，仅支持 .txt、.md、.pdf 文件")

    if not raw_bytes:
        raise ValueError("上传的文件为空")

    if len(raw_bytes) > MAX_FILE_SIZE:
        raise ValueError("文件大小超过 10 MB 上限，请拆分后上传")

    if ext in {".txt", ".md"}:
        # 优先按 UTF-8（自动去除 Windows BOM 头）解码，失败则兜底中文常见的 GB18030
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw_bytes.decode("gb18030", errors="replace")
    else:
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = []
        for page in reader.pages:
            page_text = (page.extract_text() or "").strip()
            if page_text:
                pages.append(page_text)
        text = "\n\n".join(pages)

    text = text.strip()
    if not text:
        raise ValueError("未能从文件中提取到文字（如果是 PDF，可能是纯图片扫描件）")
    return text


# ==================== 第 2 步：带重叠的智能切块 ====================


def _split_long_piece(piece: str, chunk_size: int, overlap: int) -> list[str]:
    """将超长段落拆分为不超过 chunk_size 的原子单元（按句切分，无标点超长串用滑窗兜底）。"""
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?\n])", piece) if s.strip()]
    units: list[str] = []
    step = max(1, chunk_size - overlap)

    for sent in sentences:
        if len(sent) <= chunk_size:
            units.append(sent)
            continue

        # 无标点超长串（如长代码/日志）：按固定步长滑动窗口切分
        for start in range(0, len(sent), step):
            part = sent[start : start + chunk_size].strip()
            if part:
                units.append(part)
            if start + chunk_size >= len(sent):
                break

    return units


def split_text(
    text: str,
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    """将长文档切分为约 chunk_size 字的小块，并在相邻块之间保留 overlap 字重叠。"""
    if overlap >= chunk_size:
        raise ValueError("overlap 必须小于 chunk_size")

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_paragraphs = [p.strip() for p in re.split(r"\n{2,}", normalized) if p.strip()]

    # 第 1 步（只拆不拼）：把文档拆成不超过 chunk_size 的原子单元，记录段间/段内分隔符
    units: list[tuple[str, str]] = []
    for para in raw_paragraphs:
        pieces = (
            [para]
            if len(para) <= chunk_size
            else _split_long_piece(para, chunk_size, overlap)
        )
        for idx, piece in enumerate(pieces):
            sep = "\n\n" if idx == 0 else ""
            units.append((piece, sep))

    # 第 2 步（统一合并）：只用这一处循环拼块，并在切缝处统一保留 overlap 重叠
    chunks: list[str] = []
    current = ""

    for unit, sep in units:
        if not current:
            current = unit
            continue

        candidate = f"{current}{sep}{unit}"
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            chunks.append(current)
            # 从上一块末尾摘出 overlap 字作为“上下文桥梁”，防止语义在切缝处断裂
            tail = current[-overlap:].strip() if overlap > 0 else ""
            if tail and len(tail) + len(unit) + 1 <= chunk_size:
                current = f"{tail}\n{unit}"
            else:
                current = unit

    if current:
        chunks.append(current)

    return chunks


# ==================== 第 3 步：调用 Embedding API 向量化 ====================


async def embed_texts(texts: list[str]) -> tuple[list[list[float]], str]:
    """分批调用 OpenAI 兼容 Embedding API（默认 Gemini），返回向量列表与模型名。"""
    api_key, base_url, model = get_embedding_config()
    if not api_key or "请替换" in api_key:
        raise RuntimeError(
            "尚未配置有效的 EMBEDDING_API_KEY，请先编辑 backend/.env 填入 Gemini Key 并重启后端。"
        )

    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    all_vectors: list[list[float]] = []

    for start in range(0, len(texts), EMBED_BATCH_SIZE):
        batch = texts[start : start + EMBED_BATCH_SIZE]
        resp = await client.embeddings.create(model=model, input=batch)
        # 兼容 OpenAI 与 Gemini：Gemini 兼容端点可能返回 item.index=None，
        # 仅当所有条目均携带有效整数 index 时才按 index 排序，否则保持返回顺序
        if all(item.index is not None for item in resp.data):
            ordered = sorted(resp.data, key=lambda item: item.index)
        else:
            ordered = list(resp.data)
        all_vectors.extend([item.embedding for item in ordered])

    return all_vectors, model


class UploadBusy(Exception):
    """相同内容仍在后台处理中。"""

    def __init__(self, message: str, upload_id: str | None = None):
        super().__init__(message)
        self.upload_id = upload_id


WAIT_SECONDS = 15


def _prepare_upload(user_id, filename, raw_bytes):
    chunks = split_text(extract_text(filename, raw_bytes))
    _, endpoint, model = get_embedding_config()
    return chunks, upload_index.Upload.prepare(user_id, chunks, endpoint, model)


def _transaction(db_path, operation):
    with db.get_conn(db_path) as conn:
        return operation(conn)


async def _claim_upload(upload, db_path):
    # 取消协程不会停止工作线程，必须等认领事务结束再尝试释放。
    claim = asyncio.create_task(asyncio.to_thread(_transaction, db_path, upload.claim))
    try:
        return await asyncio.shield(claim)
    except asyncio.CancelledError:
        await asyncio.gather(claim, return_exceptions=True)
        raise


async def _embed_with_renewal(chunks, upload, db_path):
    task = asyncio.create_task(embed_texts(chunks))
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=upload_index.LEASE_SECONDS / 3)
            if done:
                return task.result()
            if not await asyncio.to_thread(_transaction, db_path, upload.renew):
                raise UploadBusy("任务已被接管，请稍后刷新文档列表")
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def ingest_document(
    user_id: str,
    filename: str,
    raw_bytes: bytes,
    db_path: Path | None = None,
) -> dict:
    """同一账户内按实际切片和模型配置去重，保留首份文档名及引用。"""
    chunks, upload = await asyncio.to_thread(_prepare_upload, user_id, filename, raw_bytes)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT_SECONDS
    delay = 0.1
    try:
        while True:
            try:
                existing = await _claim_upload(upload, db_path)
                if existing:
                    return existing
                break
            except upload_index.Pending as pending:
                if loop.time() >= deadline:
                    raise UploadBusy("相同文档正在处理，请稍后查看", pending.upload_id) from None
                await asyncio.sleep(min(delay, max(0, deadline - loop.time())))
                delay = min(delay * 2, 1.0)

        embeddings, model = await _embed_with_renewal(chunks, upload, db_path)
        doc = await asyncio.to_thread(
            db.create_document_with_chunks,
            user_id=user_id, filename=filename, file_size=len(raw_bytes),
            embedding_model=model, chunks=chunks, embeddings=embeddings,
            db_path=db_path, upload=upload,
        )
        return {**doc, "reused": False}
    except UploadBusy:
        raise
    except (Exception, asyncio.CancelledError):
        # 任务取消或 API 失败也允许下一次重试。只能释放本次认领的记录。
        await asyncio.to_thread(_transaction, db_path, upload.release)
        raise


# ==================== 第 4 步：混合检索（向量余弦相似度 + 关键词 + RRF） ====================


def _tokenize_for_keyword(text: str) -> set[str]:
    """零依赖轻量分词：提取英文/数字词 + 中文 2-gram，兼顾中英文与代码名词。"""
    lowered = text.lower()
    tokens: set[str] = set()

    # 英文单词、数字、下划线标识符（如 fastapi, sqlite3, rrf）
    for word in re.findall(r"[a-z0-9_]{2,}", lowered):
        tokens.add(word)

    # 中文连续汉字切分为 2-gram（如“数据库主键” → 数据/据库/库主/主键）
    for seg in re.findall(r"[\u4e00-\u9fff]+", lowered):
        if len(seg) == 1:
            tokens.add(seg)
        else:
            for i in range(len(seg) - 1):
                tokens.add(seg[i : i + 2])

    return tokens


def rank_chunks_hybrid(
    query: str,
    query_vector: list[float],
    all_chunks: list[dict],
    top_k: int = 4,
) -> list[dict]:
    """纯计算核心（无网络 IO，便于单元测试）：用余弦相似度 + 关键词 + RRF 融合排序。"""
    if not all_chunks:
        return []

    q_vec = np.asarray(query_vector, dtype=np.float32)
    q_norm = float(np.linalg.norm(q_vec))
    query_tokens = _tokenize_for_keyword(query)

    scored_items: list[dict] = []
    for chunk in all_chunks:
        # 路 1：向量余弦相似度 = (a · b) / (|a| * |b|)，越接近 1 语义越相似
        c_vec = np.frombuffer(chunk["embedding"], dtype=np.float32)
        c_norm = float(np.linalg.norm(c_vec))
        if q_norm > 0 and c_norm > 0 and c_vec.shape == q_vec.shape:
            vec_score = float(np.dot(q_vec, c_vec) / (q_norm * c_norm))
        else:
            vec_score = 0.0

        # 路 2：关键词覆盖率打分
        if query_tokens:
            chunk_tokens = _tokenize_for_keyword(chunk["content"])
            kw_score = len(query_tokens & chunk_tokens) / len(query_tokens)
        else:
            kw_score = 0.0

        scored_items.append(
            {
                "doc_id": chunk["doc_id"],
                "filename": chunk["filename"],
                "chunk_index": chunk["chunk_index"],
                "content": chunk["content"],
                "vector_score": vec_score,
                "keyword_score": kw_score,
            }
        )

    # 按向量相似度排第 1 路名次（1-based）
    vec_order = sorted(
        range(len(scored_items)),
        key=lambda i: scored_items[i]["vector_score"],
        reverse=True,
    )
    vec_rank = {idx: rank + 1 for rank, idx in enumerate(vec_order)}

    # 按关键词命中排第 2 路名次（只给真正命中的片段计名次）
    kw_hits = [i for i, item in enumerate(scored_items) if item["keyword_score"] > 0]
    kw_order = sorted(
        kw_hits,
        key=lambda i: scored_items[i]["keyword_score"],
        reverse=True,
    )
    kw_rank = {idx: rank + 1 for rank, idx in enumerate(kw_order)}

    # RRF（倒数排名融合）：同时兼顾语义理解与精确词面命中
    results: list[dict] = []
    for i, item in enumerate(scored_items):
        # 过滤掉语义极不相关且关键词零命中的纯噪声片段
        if item["vector_score"] < 0.25 and item["keyword_score"] == 0:
            continue

        rrf_score = 1.0 / (RRF_K + vec_rank[i])
        if i in kw_rank:
            rrf_score += 1.0 / (RRF_K + kw_rank[i])

        results.append(
            {
                "doc_id": item["doc_id"],
                "filename": item["filename"],
                "chunk_index": item["chunk_index"],
                "content": item["content"],
                "vector_score": round(item["vector_score"], 4),
                "keyword_score": round(item["keyword_score"], 4),
                "score": round(rrf_score, 4),
            }
        )

    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:top_k]


async def hybrid_search(
    user_id: str,
    query: str,
    top_k: int = 4,
    db_path: Path | None = None,
) -> list[dict]:
    """对外统一检索入口：将提问向量化，并仅在该用户的知识库切片中执行混合检索。"""
    all_chunks = db.get_all_chunks(user_id=user_id, db_path=db_path)
    if not all_chunks:
        return []

    vectors, _ = await embed_texts([query])
    return rank_chunks_hybrid(
        query=query,
        query_vector=vectors[0],
        all_chunks=all_chunks,
        top_k=top_k,
    )
