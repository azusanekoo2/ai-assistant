"""PDF 物理页与原文片段的精确关系。只保存页号，不保存 PDF、版式或图片。"""

from dataclasses import dataclass
from itertools import chain

from storage import get_conn


def initialize(conn):
    # 复用现有的 documents(user_id,id) 和 doc_chunks(doc_id,id) 唯一索引。
    conn.execute("""
        CREATE TABLE IF NOT EXISTS pdf_documents (
            user_id TEXT NOT NULL,
            doc_id TEXT NOT NULL,
            page_count INTEGER NOT NULL CHECK(page_count > 0),
            PRIMARY KEY(user_id, doc_id),
            FOREIGN KEY(user_id, doc_id) REFERENCES documents(user_id, id) ON DELETE CASCADE
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS pdf_chunk_pages (
            user_id TEXT NOT NULL,
            doc_id TEXT NOT NULL,
            chunk_id INTEGER NOT NULL,
            page_number INTEGER NOT NULL CHECK(page_number > 0),
            PRIMARY KEY(user_id, doc_id, page_number, chunk_id),
            FOREIGN KEY(user_id, doc_id) REFERENCES pdf_documents(user_id, doc_id) ON DELETE CASCADE,
            FOREIGN KEY(doc_id, chunk_id) REFERENCES doc_chunks(doc_id, id) ON DELETE CASCADE
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pdf_chunk ON pdf_chunk_pages(doc_id, chunk_id, user_id, page_number)")


@dataclass(frozen=True)
class Origin:
    count: int
    locations: list[tuple[int, ...]]

    def write(self, conn, user_id, doc_id):
        """只在新文档首次入库的事务内调用。等价文件不覆盖第一份的页号。"""
        conn.execute("INSERT INTO pdf_documents(user_id, doc_id, page_count) VALUES (?, ?, ?)",
                     (user_id, doc_id, self.count))
        chunks = conn.execute(
            """SELECT c.id, c.chunk_index FROM doc_chunks c JOIN documents d ON d.id = c.doc_id
               WHERE d.user_id = ? AND d.id = ? ORDER BY c.chunk_index""", (user_id, doc_id),
        )

        def rows():
            for pos, (chunk, pages) in enumerate(zip(chunks, self.locations, strict=True), 1):
                if chunk["chunk_index"] != pos or not valid_pages(pages, self.count):
                    raise ValueError("PDF 页号与片段不一致")
                for page in pages:
                    yield user_id, doc_id, chunk["id"], page

        conn.executemany(
            "INSERT INTO pdf_chunk_pages(user_id, doc_id, chunk_id, page_number) VALUES (?,?,?,?)", rows(),
        )


def valid_pages(pages, maximum=2**31 - 1):
    return (isinstance(pages, (list, tuple)) and bool(pages)
            and all(type(p) is int and 1 <= p <= maximum for p in pages)
            and all(a < b for a, b in zip(pages, pages[1:])))


def annotate(conn, user_id, records, doc_id=None):
    """在已有读取快照中，批量补齐当前实际展示的片段。没有来源的资料维持原字段。"""
    targets = {}
    for item in records:
        if not item.get("chunk_index"):
            continue
        if not doc_id and not item.get("filename", "").lower().endswith(".pdf"):
            continue
        key = (doc_id or item.get("doc_id") or item["id"], item["chunk_index"])
        targets.setdefault(key, []).append(item)
    if not targets:
        return
    values = ",".join("(?, ?)" for _ in targets)
    pages = conn.execute(
        f"""WITH wanted(doc_id, n) AS (VALUES {values})
            SELECT d.id, c.chunk_index, p.page_number FROM wanted w
            JOIN documents d ON d.id = w.doc_id
            JOIN doc_chunks c ON c.doc_id = d.id AND c.chunk_index = w.n
            JOIN pdf_chunk_pages p ON p.user_id = d.user_id AND p.doc_id = d.id AND p.chunk_id = c.id
            WHERE d.user_id = ? ORDER BY p.page_number""",
        (*chain.from_iterable(targets), user_id),
    )
    for key, index, number in pages:
        for item in targets[key, index]:
            item.setdefault("pdf_pages", []).append(number)


def page_count(conn, user_id, doc_id):
    row = conn.execute(
        """SELECT p.page_count FROM pdf_documents p JOIN documents d
           ON d.user_id = p.user_id AND d.id = p.doc_id WHERE p.user_id = ? AND p.doc_id = ?""", (user_id, doc_id),
    ).fetchone()
    return row[0] if row else None


def locate(user_id, doc_id, page, db_path=None):
    """返回该物理页所涉首尾片段。空白页没有目标，不跳到相邻的其他页。"""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN")
        count = page_count(conn, user_id, doc_id)
        if count is None:
            return None
        if not 1 <= page <= count:
            raise ValueError("页码超出 PDF 范围")
        row = conn.execute(
            """SELECT min(c.chunk_index) AS first, max(c.chunk_index) AS last
               FROM pdf_chunk_pages p JOIN doc_chunks c ON c.doc_id = p.doc_id AND c.id = p.chunk_id
               JOIN documents d ON d.id = p.doc_id AND d.user_id = p.user_id
               WHERE p.user_id = ? AND p.doc_id = ? AND p.page_number = ?""",
            (user_id, doc_id, page),
        ).fetchone()
        return {"page": page, "page_count": count, "first_chunk": row["first"], "last_chunk": row["last"]}


def page_label(pages):
    """连续页合并，空白页造成的不连续区间分别显示。"""
    if not valid_pages(pages):
        return ""
    groups = []
    first = last = pages[0]
    for page in pages[1:]:
        if page != last + 1:
            groups.append(str(first) if first == last else f"{first}–{last}")
            first = page
        last = page
    groups.append(str(first) if first == last else f"{first}–{last}")
    return "PDF 第 " + "、".join(groups) + " 页"
