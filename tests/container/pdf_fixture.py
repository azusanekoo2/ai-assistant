"""用内置字体生成小型离线测试 PDF。"""

import io

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def pdf(*lines, locked=False):
    writer = PdfWriter()
    for line in lines:
        page = writer.add_blank_page(width=144, height=144)
        if not line:
            continue
        font = DictionaryObject({NameObject(k): NameObject(v) for k, v in (
            ("/Type", "/Font"), ("/Subtype", "/Type1"), ("/BaseFont", "/Helvetica"))})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F"): font})
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F 12 Tf 12 100 Td ({line}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
    if locked:
        writer.encrypt("fixture")
    dest = io.BytesIO()
    writer.write(dest)
    return dest.getvalue()
