"""RAG 核心引擎（阶段 3：文档解析 → 智能切块 → Gemini 向量化 → 混合检索 RRF）。

不套重型黑盒框架，用清晰直白的 Python + NumPy 完整呈现 RAG 的每一个底层步骤：
1. extract_text：提取 .txt / .md / .pdf 纯文本
2. split_text：按段落与句子切分并保留上下文重叠（Overlap）
3. embed_texts：调用 OpenAI 兼容 Embedding API（默认 Gemini）分批生成向量
4. hybrid_search：向量余弦相似度 + 关键词匹配 + RRF 倒数排名融合
"""

import asyncio
from functools import partial
import hashlib
import io
import logging
import os
import re
from pathlib import Path

import numpy as np
from openai import AsyncOpenAI, OpenAIError
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError

import db
import document_store
import retrieval
import semantic_index
from retrieval import RRF_K, rank_chunks_hybrid, tokenize as _tokenize_for_keyword
import upload_index
from vector_data import InvalidEmbedding, StagedVectors, checked_vector

ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf"}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 单文件上限 10 MiB
MAX_PDF_CHARS = MAX_FILE_SIZE  # 防止压缩后的 PDF 产生远超同等纯文本的索引任务
CHUNK_SIZE = 500
CHUNK_OVERLAP = 80
EMBED_BATCH_SIZE = 32  # 单次向量化请求最大条数，防止长文档超限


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


class DocumentError(ValueError):
    """可向上传者展示的文件校验错误。"""


class EmbeddingNotConfigured(RuntimeError):
    """本机未配置向量模型。"""

    def __init__(self):
        super().__init__("尚未配置有效的 EMBEDDING_API_KEY，请先配置向量模型密钥。")


def _pdf_text(raw_bytes):
    if b"%PDF-" not in raw_bytes:
        raise DocumentError("无法识别 PDF 格式，请检查文件类型或重新导出")
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = []
        total = 0
        for page in reader.pages:
            page_text = (page.extract_text() or "").strip()
            if page_text:
                total += len(page_text) + (2 if pages else 0)
                if total > MAX_PDF_CHARS:
                    raise DocumentError("PDF 提取的文字过多，请拆分后分次上传")
                pages.append(page_text)
        return "\n\n".join(pages)
    except DocumentError:
        raise
    except FileNotDecryptedError:
        raise DocumentError("PDF 受密码保护，请解锁后重新上传") from None
    except Exception:
        # pypdf 的底层异常可能包含原始文件内容。
        raise DocumentError("无法读取 PDF，请检查文件完整性、密码保护或重新导出") from None


def extract_text(filename: str, raw_bytes: bytes) -> str:
    """从上传的文件字节中提取纯文本，支持 .txt / .md / .pdf。"""
    return extract_with_format(filename, raw_bytes)[0]


def extract_with_format(filename: str, raw_bytes: bytes) -> tuple[str, str]:
    """导入前检查与正式切片共用同一解析器，同时给出解码方式。"""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentError("暂不支持此格式，仅支持 .txt、.md、.pdf 文件")

    if not raw_bytes:
        raise DocumentError("上传的文件为空")

    if len(raw_bytes) > MAX_FILE_SIZE:
        raise DocumentError("文件大小超过 10 MB 上限，请拆分后上传")

    if ext in {".txt", ".md"}:
        # 优先按 UTF-8（自动去除 Windows BOM 头）解码，失败则兜底中文常见的 GB18030
        try:
            text = raw_bytes.decode("utf-8-sig")
            encoding = "UTF-8 BOM" if raw_bytes.startswith(b"\xef\xbb\xbf") else "UTF-8"
        except UnicodeDecodeError:
            text = raw_bytes.decode("gb18030", errors="replace")
            encoding = "GB18030"
    else:
        text = _pdf_text(raw_bytes)
        encoding = "PDF"

    text = text.strip()
    if not text:
        raise DocumentError("未能从文件中提取到文字（如果是 PDF，可能是纯图片扫描件）")
    return text, encoding


# ==================== 第 2 步：带重叠的智能切块 ====================


def _parts(text, separator):
    """逐段迭代，保留 re.split 后逐项 strip 并忽略空串的行为。"""
    start = 0
    for match in re.finditer(separator, text):
        part = text[start:match.start()].strip()
        if part:
            yield part
        start = match.end()
    part = text[start:].strip()
    if part:
        yield part


def _split_long_piece(piece: str, chunk_size: int, overlap: int):
    for sent in _parts(piece, r"(?<=[。！？!?\n])"):
        if len(sent) <= chunk_size:
            yield sent
            continue
        # 无标点超长串（如代码、日志）按固定步长滑动，末尾只取一次。
        for start in range(0, len(sent), chunk_size - overlap):
            part = sent[start:start + chunk_size].strip()
            if part:
                yield part
            if start + chunk_size >= len(sent):
                break


def _units(text, chunk_size, overlap):
    for para in _parts(text, r"\n{2,}"):
        if len(para) <= chunk_size:
            yield para, "\n\n"
            continue
        for idx, piece in enumerate(_split_long_piece(para, chunk_size, overlap)):
            yield piece, "\n\n" if idx == 0 else ""


def split_text(
    text: str,
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    """将长文档切分为约 chunk_size 字的小块，并在相邻块之间保留 overlap 字重叠。"""
    if overlap >= chunk_size:
        raise ValueError("overlap 必须小于 chunk_size")

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    # 按需读取段落和句子，避免大量短句文件的中间列表占用数百 MiB。
    chunks: list[str] = []
    current = ""

    for unit, sep in _units(normalized, chunk_size, overlap):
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


async def embed_texts(
    texts: list[str], *, on_batch=None, staging: StagedVectors | None = None,
) -> tuple[list[np.ndarray] | StagedVectors, str]:
    """逐批检查模型响应并压缩为 float32，避免长期持有大量 Python 浮点对象。"""
    api_key, base_url, model = get_embedding_config()
    if not is_embedding_configured():
        raise EmbeddingNotConfigured()

    vectors = staging if staging is not None else []
    async with AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=60.0) as client:
        for start in range(0, len(texts), EMBED_BATCH_SIZE):
            batch = texts[start:start + EMBED_BATCH_SIZE]
            resp = await client.embeddings.create(model=model, input=batch)
            ordered = list(resp.data)
            if len(ordered) != len(batch):
                raise InvalidEmbedding("向量服务返回的数量与切片不符")
            # 兼容 Gemini 所有 index 均为空的情况。索引不完整或重复时不能静默错配。
            indices = [item.index for item in ordered]
            if any(i is not None for i in indices):
                if not all(type(i) is int for i in indices) or sorted(indices) != list(range(len(batch))):
                    raise InvalidEmbedding("向量服务返回的切片序号无效")
                ordered.sort(key=lambda item: item.index)
            if staging is not None:
                await _offload_atomic(staging.append_batch, ordered)
            else:
                for item in ordered:
                    vectors.append(checked_vector(item.embedding, vectors[0].size if vectors else None))
            del resp, ordered
            if on_batch:
                await on_batch(len(vectors))
    return vectors, model


class UploadBusy(Exception):
    """相同内容仍在后台处理中。"""

    def __init__(self, message: str, upload_id: str | None = None):
        super().__init__(message)
        self.upload_id = upload_id


WAIT_SECONDS = 15


def _prepare_upload(user_id, filename, raw_bytes, keyword_only=False):
    chunks = split_text(extract_text(filename, raw_bytes))
    return chunks, index_for_file(user_id, filename, raw_bytes, chunks, keyword_only)


def index_for_file(user_id, filename, raw_bytes, chunks, keyword_only):
    """只计算去重和配置标识，不在此处认领任务或请求模型。"""
    _, endpoint, model = get_embedding_config()
    kind = "pdf" if Path(filename).suffix.lower() == ".pdf" else "text"
    parts = (user_id, endpoint, model, kind, len(raw_bytes), hashlib.sha256(raw_bytes).hexdigest())
    file_key = upload_index.source_key(*parts, keyword_only=True)
    key = file_key if keyword_only else upload_index.source_key(*parts)
    return upload_index.Upload.prepare(
        user_id, chunks, endpoint, model, filename=filename, source=key, file_key=file_key, keyword_only=keyword_only,
    )


def _transaction(db_path, operation):
    with db.get_conn(db_path) as conn:
        return operation(conn)


async def _offload_atomic(fn, *args, **kwargs):
    # 取消协程不会停止工作线程。等本次 IO 结束后再释放租约或关闭临时文件。
    operation = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(operation)
    except asyncio.CancelledError:
        while not operation.done():
            try:
                await asyncio.shield(operation)
            except (Exception, asyncio.CancelledError):
                pass
        if not operation.cancelled():
            operation.exception()
        raise


async def _embed_with_renewal(chunks, upload, db_path, staging):
    async def progress(completed):
        if not await asyncio.to_thread(_transaction, db_path, partial(upload.progress, completed=completed)):
            raise UploadBusy("任务已被接管，请稍后刷新文档列表")

    options = {"on_batch": progress, "staging": staging} if staging is not None else {}
    task = asyncio.create_task(embed_texts(chunks, **options))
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


async def _finish_upload(upload, chunks, filename, size, db_path):
    staging = StagedVectors() if upload.space is not None and len(chunks) > EMBED_BATCH_SIZE else None
    try:
        if upload.space is None:
            embeddings, model = None, ""
        else:
            _, endpoint, configured = get_embedding_config()
            if upload_index.space_id(endpoint, configured) != upload.space:
                raise upload_index.IndexConflict("索引配置已改变，请重新确认")
            embeddings, model = await _embed_with_renewal(chunks, upload, db_path, staging)
        if upload.upgrade_id:
            _, current_endpoint, current_model = get_embedding_config()
            if model != current_model or upload_index.space_id(current_endpoint, model) != upload.space:
                raise upload_index.IndexConflict("模型配置已改变，原索引保持不变")
            return await _offload_atomic(semantic_index.publish, upload, chunks, embeddings, model, db_path)
        doc = await _offload_atomic(
            db.create_document_with_chunks,
            user_id=upload.user_id, filename=filename, file_size=size,
            embedding_model=model, chunks=chunks, embeddings=embeddings,
            db_path=db_path, upload=upload,
        )
        return {**doc, "reused": False}
    finally:
        if staging is not None:
            await _offload_atomic(staging.close)


async def _background_upload(upload, chunks, filename, size, db_path):
    """只携带已解析切片，响应发送完即可关闭原始上传文件。"""
    try:
        await _finish_upload(upload, chunks, filename, size, db_path)
    except (Exception, asyncio.CancelledError) as exc:
        await asyncio.to_thread(_transaction, db_path, upload.release)
        if isinstance(exc, asyncio.CancelledError):
            raise
        # 外部错误可能包含文件原文或凭证，只记错误类型。
        logging.getLogger(__name__).warning("后台文档处理失败 (%s)", type(exc).__name__)


async def ingest_document(
    user_id: str,
    filename: str,
    raw_bytes: bytes,
    db_path: Path | None = None,
    *,
    enqueue=None,
    keyword_only: bool = False,
    review_id: str | None = None,
) -> dict:
    """同一账户内按实际切片和模型配置去重，保留首份文档名及引用。"""
    chunks, upload = await asyncio.to_thread(_prepare_upload, user_id, filename, raw_bytes, keyword_only)
    if review_id is not None and upload.review_id(EMBED_BATCH_SIZE) != review_id:
        raise upload_index.IndexConflict("文件或导入配置已变化，请重新检查后确认")
    return await _run_upload(upload, chunks, len(raw_bytes), db_path, enqueue)


async def upgrade_document(user_id, doc_id, plan_id, db_path=None, *, enqueue=None, replace_existing=False):
    _, endpoint, model = get_embedding_config()
    doc, chunks, upload = await asyncio.to_thread(
        semantic_index.prepare, user_id, doc_id, plan_id, endpoint, model, EMBED_BATCH_SIZE, db_path,
        replace_existing=replace_existing,
    )
    if upload is None:
        return doc
    if not is_embedding_configured():
        raise EmbeddingNotConfigured()
    return await _run_upload(upload, chunks, doc["file_size"], db_path, enqueue)


async def _run_upload(upload, chunks, size, db_path, enqueue):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (0 if upload.upgrade_id else WAIT_SECONDS)
    delay = 0.1
    try:
        while True:
            try:
                existing = await _offload_atomic(_transaction, db_path, upload.claim)
                if existing:
                    return existing
                break
            except upload_index.Pending as pending:
                if loop.time() >= deadline:
                    raise UploadBusy("相同文档正在处理，请稍后查看", pending.upload_id) from None
                await asyncio.sleep(min(delay, max(0, deadline - loop.time())))
                delay = min(delay * 2, 1.0)

        if enqueue is not None and upload.space is not None:
            if not is_embedding_configured():
                raise EmbeddingNotConfigured()
            enqueue(_background_upload, upload, chunks, upload.filename, size, db_path)
            return {"status": "pending", "upload_id": upload.upload_id,
                    "total_chunks": len(chunks), "processed_chunks": 0}
        return await _finish_upload(upload, chunks, upload.filename, size, db_path)
    except UploadBusy:
        raise
    except (Exception, asyncio.CancelledError):
        # 任务取消或 API 失败也允许下一次重试。只能释放本次认领的记录。
        await asyncio.to_thread(_transaction, db_path, upload.release)
        raise


# ==================== 第 4 步：混合检索（向量余弦相似度 + 关键词 + RRF） ====================


async def hybrid_search(
    user_id: str,
    query: str,
    top_k: int = 4,
    db_path: Path | None = None,
    *, document_ids: list[str] | None = None,
) -> list[dict]:
    """仅在本账户存在兼容索引时请求模型。向量不可用时保留关键词检索。"""
    hits, _ = await search_passages(
        user_id, query, top_k, db_path, document_ids=document_ids, use_semantic=True,
    )
    return hits


async def search_passages(
    user_id: str,
    query: str,
    top_k: int,
    db_path: Path | None = None,
    *, document_ids: list[str] | None = None,
    use_semantic: bool = False,
) -> tuple[list[dict], str]:
    """对话与资料库共用排序，显式给出查询向量是否可用。纯关键词请求不访问模型。"""
    if not query.strip() or top_k <= 0:
        return [], "not_requested"
    _, endpoint, model = get_embedding_config()
    space = upload_index.space_id(endpoint, model)
    vector = None
    state = "not_requested"
    if use_semantic:
        state = "no_compatible_index"
        if await asyncio.to_thread(document_store.has_vectors, user_id, endpoint, model, db_path, document_ids):
            state = "unavailable"
            try:
                vectors, response_model = await embed_texts([query])
                if len(vectors) == 1 and model == response_model:
                    vector = checked_vector(vectors[0])
                    state = "ready"
            except EmbeddingNotConfigured:
                state = "not_configured"
            except (OpenAIError, InvalidEmbedding, RuntimeError, OSError):
                # 不回显供应商请求体、密钥或错误全文。取消信号仍正常向上传递。
                pass
    hits = await asyncio.to_thread(
        retrieval.search, user_id, query, vector, space, model, top_k, db_path, document_ids,
    )
    return hits, state
