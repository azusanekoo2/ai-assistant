"""共用一套切片规则。PDF 额外保留物理页号，编号从 1 开始。"""

import re

CHUNK_SIZE = 500
CHUNK_OVERLAP = 80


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


def _split(pages, chunk_size, overlap, track):
    if overlap >= chunk_size:
        raise ValueError("overlap 必须小于 chunk_size")
    chunks, locations = [], []
    current = ""
    owners = []

    def record():
        chunks.append(current)
        if track:
            # 分隔符不属于任一页。尾段里的文字也保留实际来源。
            locations.append(tuple(sorted(set(owners) - {0})))

    for page, text in pages:
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        for unit, sep in _units(normalized, chunk_size, overlap):
            if not current:
                current = unit
                if track:
                    owners = [page] * len(unit)
                continue

            candidate = f"{current}{sep}{unit}"
            if len(candidate) <= chunk_size:
                current = candidate
                if track:
                    owners.extend([0] * len(sep))
                    owners.extend([page] * len(unit))
            else:
                record()
                tail = current[-overlap:].strip() if overlap > 0 else ""
                if tail and len(tail) + len(unit) + 1 <= chunk_size:
                    current = f"{tail}\n{unit}"
                    if track:
                        # 每个 unit 已去掉尾部空白，因此 tail 仍是上一个片段的精确后缀。
                        owners = owners[-len(tail):] + [0] + [page] * len(unit)
                else:
                    current = unit
                    if track:
                        owners = [page] * len(unit)
    if current:
        record()
    return chunks, locations


def split_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """与 PDF 共用片段边界。纯文本不生成也不维护页号列表。"""
    return _split([(0, text)], chunk_size, overlap, False)[0]


def split_pages(pages, chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    # 每个非空页在读取时已 strip。新页的首段延用与双换行拼接后相同的分段方式。
    return _split(pages, chunk_size, overlap, True)
