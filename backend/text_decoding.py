"""有字节序标记时精确解码 UTF-16/32。没有标记时沿用 UTF-8 与 GB18030。"""

import codecs

# UTF-32 LE 与 UTF-16 LE 的前两字节相同，必须先检测长标记。
_WIDE = (
    (codecs.BOM_UTF32_LE, "utf32", "UTF-32 LE"),
    (codecs.BOM_UTF32_BE, "utf32", "UTF-32 BE"),
    (codecs.BOM_UTF16_LE, "utf16", "UTF-16 LE"),
    (codecs.BOM_UTF16_BE, "utf16", "UTF-16 BE"),
)


def detect(raw: bytes) -> tuple[str, str]:
    for marker, kind, name in _WIDE:
        if raw.startswith(marker):
            return kind, name
    return "text", "UTF-8 BOM" if raw.startswith(codecs.BOM_UTF8) else "UTF-8"


def decode(raw: bytes) -> tuple[str, str]:
    kind, name = detect(raw)
    if kind != "text":
        # Python 根据 BOM 确定字节序。截断或含无效码点时保留解码失败，不按其他编码猜测。
        return raw.decode(kind), name
    try:
        return raw.decode("utf-8-sig"), name
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace"), "GB18030"
