"""用标准库构造 DOCX 的最小部件，单测、浏览器和断网容器共用。"""

from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

DEFAULT_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


def paragraph(value):
    return f'<w:p><w:r><w:t xml:space="preserve">{escape(value)}</w:t></w:r></w:p>'


def table(rows):
    return "<w:tbl>" + "".join(
        "<w:tr>" + "".join("<w:tc>" + paragraph(c) + "</w:tc>" for c in row) + "</w:tr>"
        for row in rows
    ) + "</w:tbl>"


def docx(body, *, ns=DEFAULT_NS, media=MIME, before="", extra=None, encoding="utf-8", compression=ZIP_DEFLATED):
    data = BytesIO()
    with ZipFile(data, "w", compression=compression) as archive:
        archive.writestr("[Content_Types].xml", (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/word/document.xml" ContentType="{media}"/></Types>'
        ))
        archive.writestr("_rels/.rels", (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="word/document.xml" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"/>'
            '</Relationships>'
        ))
        archive.writestr("word/document.xml", (
            before + f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
        ).encode(encoding))
        for part, content in (extra or {}).items():
            archive.writestr(part, content)
    return data.getvalue()
