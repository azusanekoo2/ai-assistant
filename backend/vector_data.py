"""保证新入库的每条向量都是有限、非零且同维的 float32 一维数组。"""

import tempfile

import numpy as np

SPOOL_LIMIT = 2 * 1024 * 1024


class InvalidEmbedding(ValueError):
    """向量服务返回的内容不满足约定。"""


def checked_vector(values, size=None):
    try:
        with np.errstate(over="ignore", invalid="ignore"):
            data = np.asarray(values, dtype=np.float32)
            norm = float(np.linalg.norm(data)) if data.ndim == 1 else 0.0
    except (ValueError, TypeError, OverflowError):
        raise InvalidEmbedding("向量服务返回了无效数据，请重试") from None
    if not np.isfinite(norm) or norm <= 0 or (size is not None and data.size != size):
        raise InvalidEmbedding("向量维度不一致或数据无效，请检查模型配置")
    return data


class StagedVectors:
    """单个请求独占的 float32 顺序缓冲。大于 2 MiB 后转为自动清理的临时文件。"""

    def __init__(self):
        self._file = tempfile.SpooledTemporaryFile(max_size=SPOOL_LIMIT, mode="w+b")
        self._count = 0
        self._width = None

    def __len__(self):
        return self._count

    def append_batch(self, items):
        # 每批都在工作线程中转换和校验，不在 SQLite 写事务内调用模型。
        for item in items:
            vector = checked_vector(item.embedding, self._width)
            self._width = vector.size
            if self._file.write(vector.tobytes()) != vector.nbytes:
                raise OSError("暂存向量不完整")
            self._count += 1

    def blobs(self):
        self._file.seek(0)
        width = self._width * np.dtype(np.float32).itemsize
        for _ in range(self._count):
            blob = self._file.read(width)
            if len(blob) != width:
                raise OSError("暂存向量不完整")
            yield blob

    def close(self):
        self._file.close()


def vector_blobs(embeddings):
    """入库前校验普通列表。暂存向量已按批校验过，顺序读取即可。"""
    if isinstance(embeddings, StagedVectors):
        return embeddings.blobs()
    vectors = []
    for values in embeddings:
        vectors.append(checked_vector(values, vectors[0].size if vectors else None))
    return (vector.tobytes() for vector in vectors)
