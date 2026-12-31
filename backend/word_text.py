"""按文件顺序提取 DOCX 正文和表格。只读主文档 XML，不解包到磁盘，不跟随关系。"""

from io import BytesIO
import struct
from xml.parsers import expat
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

MAX_PARTS = 4096
MAX_XML_BYTES = 24 * 1024 * 1024
MAX_ELEMENTS = 500_000
MAX_DEPTH = 128
MAX_CHARS = 10 * 1024 * 1024
CONTENT_TYPES = "[Content_Types].xml"
MAIN = "word/document.xml"
DOC_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types}"
WORD_NS = ("http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
           "http://purl.oclc.org/ooxml/wordprocessingml/main}")
_INVALID = "无法读取 DOCX，请检查文件完整性或用 Word 重新另存为 .docx"
_TOO_BIG = "DOCX 正文过长或结构过于复杂，请拆分后上传"


class WordError(ValueError):
    """只使用预先定义的消息，不向上传者回显 XML 或压缩包错误。"""


def _unsupported(*_):
    raise WordError("不支持含宏、加密或特殊 XML 声明的文档，请另存为普通 .docx")


def _parse(archive, part, reader, limit):
    info = archive.getinfo(part)
    if info.compress_type not in (ZIP_STORED, ZIP_DEFLATED) or info.flag_bits & 1:
        _unsupported()
    if info.file_size > limit:
        raise WordError(_TOO_BIG)

    depth = count = 0

    def start(tag, attrs):
        nonlocal depth, count
        depth += 1
        count += 1
        if depth > MAX_DEPTH or count > MAX_ELEMENTS:
            raise WordError(_TOO_BIG)
        reader.start(tag, attrs, depth)

    def end(tag):
        nonlocal depth
        reader.end(tag, depth)
        depth -= 1

    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = _unsupported
    parser.EntityDeclHandler = _unsupported
    parser.ExternalEntityRefHandler = _unsupported
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = getattr(reader, "data", None)
    size = 0
    with archive.open(info) as stream:
        while block := stream.read(65536):
            size += len(block)
            if size > limit:
                raise WordError(_TOO_BIG)
            parser.Parse(block, False)
    parser.Parse(b"", True)
    if size != info.file_size:
        raise WordError(_INVALID)


class _Types:
    found = False

    def start(self, tag, attrs, depth):
        if depth == 1 and tag != TYPES_NS + "Types":
            raise WordError(_INVALID)
        kind = attrs.get("ContentType", "")
        if "macroenabled" in kind.lower() or "vbaproject" in kind.lower():
            _unsupported()
        if depth == 2 and tag == TYPES_NS + "Override" and attrs.get("PartName") == "/" + MAIN:
            if self.found or kind != DOC_TYPE:
                raise WordError(_INVALID)
            self.found = True

    def end(self, tag, depth):
        if depth == 1 and not self.found:
            raise WordError(_INVALID)


# 忽略未知子树，包括图形、文本框、域代码、删除修订和内容控件属性。
_CONTAINERS = {"hyperlink", "ins", "moveTo", "smartTag", "sdt", "sdtContent", "customXml", "fldSimple", "tbl"}
_MARKS = {"tab": "\t", "br": "\n", "cr": "\n", "noBreakHyphen": "‑"}


class _Body:
    def __init__(self):
        self.prefix = ""
        self.skipped = None
        self.body = False
        self.seen = False
        self.blocks = []
        self.rows = []
        self.table_properties = None
        self.paragraph = None
        self.run = None
        self.in_text = self.hidden = False
        self.characters = 0

    def start(self, tag, attrs, depth):
        if self.skipped is not None:
            return
        if depth == 1:
            self.prefix = next((ns for ns in WORD_NS if tag == ns + "document"), "")
            if not self.prefix:
                raise WordError(_INVALID)
            return
        name = tag.removeprefix(self.prefix) if tag.startswith(self.prefix) else ""
        if depth == 2 and name == "body":
            if self.seen:
                raise WordError(_INVALID)
            self.body = self.seen = True
        elif not self.body:
            self.skipped = depth
        elif self.table_properties:
            # 修订模式删除整行或整格时，Word 可能只在行或单元格属性上标记删除。
            # 跳过属性的其他子树，尤其不能把旧版本属性解释为当前版本。
            kind, level = self.table_properties
            if kind == "trPr" and name == "del" and self.rows:
                self.rows.pop()
            elif kind == "tcPr" and name == "cellDel" and self.rows and self.rows[-1]:
                self.rows[-1].pop()
            else:
                self.skipped = depth
                return
            self.skipped = level - 1
            self.table_properties = None
        elif name in ("trPr", "tcPr") and self.rows and self.paragraph is None:
            self.table_properties = name, depth
        elif name in _CONTAINERS:
            return
        elif name == "tr" and self.paragraph is None:
            self.rows.append([])
        elif name == "tc" and self.rows and self.paragraph is None:
            self.rows[-1].append([])
        elif name == "p" and self.paragraph is None:
            self.paragraph = []
        elif name == "r" and self.paragraph is not None and self.run is None:
            self.run = []
            self.hidden = False
        elif name == "rPr" and self.run is not None:
            return
        elif name in ("vanish", "webHidden") and self.run is not None:
            if attrs.get(self.prefix + "val", "1").lower() not in ("off", "false", "0"):
                self.hidden = True
        elif name == "t" and self.run is not None and not self.in_text:
            self.in_text = True
        elif name in _MARKS and self.run is not None:
            self._append(_MARKS[name])
        else:
            self.skipped = depth

    def _append(self, text):
        self.characters += len(text)
        if self.characters > MAX_CHARS:
            raise WordError(_TOO_BIG)
        self.run.append(text)

    def data(self, text):
        if self.in_text and self.skipped is None:
            self._append(text)

    def _block(self, text):
        if not text:
            return
        if self.rows:
            if not self.rows[-1]:
                raise WordError(_INVALID)
            self.rows[-1][-1].append(text)
        else:
            self.blocks.append(text)

    def end(self, tag, depth):
        if self.skipped is not None:
            if self.skipped == depth:
                self.skipped = None
            return
        name = tag.removeprefix(self.prefix)
        if name in ("trPr", "tcPr"):
            self.table_properties = None
        elif name == "body":
            self.body = False
        elif name == "t":
            self.in_text = False
        elif name == "r":
            if not self.hidden:
                self.paragraph.append("".join(self.run))
            self.run = None
        elif name == "p":
            self._block("".join(self.paragraph).strip())
            self.paragraph = None
        elif name == "tr":
            cells = ["\n".join(cell) for cell in self.rows.pop()]
            if any(cells):
                self._block(" | ".join(cells))

    def result(self):
        text = "\n\n".join(self.blocks).strip()
        if not text:
            raise WordError("DOCX 正文中没有可提取的文字，请检查是否只有图片或文本框")
        if len(text) > MAX_CHARS:
            raise WordError(_TOO_BIG)
        return text


def extract(raw):
    if raw.startswith(b"\xd0\xcf\x11\xe0"):
        raise WordError("文件可能受密码保护或采用旧版 Word 格式，请解锁后另存为 .docx")
    # 先检查目录记录数量，避免对含大量空成员的文件创建整批 ZipInfo。
    if raw.count(b"PK\x01\x02") > MAX_PARTS:
        raise WordError(_TOO_BIG)
    try:
        with ZipFile(BytesIO(raw)) as archive:
            members = archive.infolist()
            if len(members) > MAX_PARTS:
                raise WordError(_TOO_BIG)
            for part in (CONTENT_TYPES, MAIN):
                if sum(i.filename.casefold() == part.casefold() for i in members) != 1:
                    raise WordError(_INVALID)
            if any(i.filename.casefold().endswith("vbaproject.bin") for i in members):
                _unsupported()
            _parse(archive, CONTENT_TYPES, _Types(), 1024 * 1024)
            reader = _Body()
            _parse(archive, MAIN, reader, MAX_XML_BYTES)
            return reader.result()
    except WordError:
        raise
    except (BadZipFile, expat.ExpatError, OSError, ValueError, LookupError, RuntimeError,
            zlib.error, EOFError, struct.error, OverflowError):
        raise WordError(_INVALID) from None
