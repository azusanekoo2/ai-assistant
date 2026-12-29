"""保证新入库的每条向量都是有限、非零且同维的 float32 一维数组。"""

import numpy as np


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
