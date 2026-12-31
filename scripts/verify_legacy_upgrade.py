"""用固定的两个本地 Git 提交生成旧库，再在临时目录演练升级。无需真实账户、密钥或网络。"""

import asyncio
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MAIN = "0dc84f6b7fe0324576f5d33c71633abd26ee8f31"
DEDUP = "a4028eca4a22db85f05a0e5c3811d0fac13ea246"
TEXT = ("交接手册：编号 AX-928。\n\n" + "班次交接要点。\n\n" * 185).encode()


async def seed(folder):
    """子进程只加载指定版本的三个模块，绝不读取开发目录中的数据库或环境文件。"""
    sys.path.insert(0, str(folder))
    import db
    import rag

    db.init_db()
    metadata = []
    for index in range(2):
        user = db.create_user(f"user{index}", "synthetic-only")["id"]
        chunks = rag.split_text(rag.extract_text("old.txt", TEXT))
        vectors = [[float(index + 1), float(i + 1)] for i in range(len(chunks))]
        with patch.object(rag, "embed_texts", return_value=(vectors, "local")):
            doc = await rag.ingest_document(user, "old.txt", TEXT)
            item = await rag.ingest_document(user, "renamed.txt", TEXT)
        session = db.create_session(user)["id"]
        db.add_message(session, "user", f"旧问题 {index}")
        sources = [{"filename": "old.txt", "doc_id": doc["id"], "chunk_index": 1, "content": chunks[0]}]
        db.add_message(session, "assistant", "旧回复", sources=sources, prompt_tokens=12,
                       completion_tokens=5, trace={"model": "local"})
        metadata.append({"user": user, "doc": doc["id"], "copy": item["id"], "session": session})
        if hasattr(rag, "upload_index"):
            _, endpoint, model = rag.get_embedding_config()
            job = rag.upload_index.Upload.prepare(user, ["正在处理"], endpoint, model)
            with db.get_conn() as conn:
                job.claim(conn)
            metadata[-1]["pending"] = job.fingerprint
    (folder / "fixture.json").write_text(json.dumps(metadata), encoding="utf-8")


def snapshot(path, records):
    # 按账号逐一核对迁移前后所有原有列，包含向量 BLOB、旧引用快照和租约。
    sql = [
        "SELECT id,username,password_hash,created_at FROM users WHERE id=?",
        "SELECT id,title,created_at,updated_at FROM sessions WHERE user_id=? ORDER BY id",
        """SELECT m.id,m.session_id,m.content,m.role,m.sources_json,m.trace_json,
                  m.prompt_tokens,m.completion_tokens,m.created_at FROM messages m
           JOIN sessions s ON s.id=m.session_id WHERE s.user_id=? ORDER BY m.id""",
        """SELECT id,filename,file_size,chunk_count,embedding_model,created_at
           FROM documents WHERE user_id=? ORDER BY id""",
        """SELECT c.id,c.doc_id,c.chunk_index,c.content,c.embedding FROM doc_chunks c
           JOIN documents d ON d.id=c.doc_id WHERE d.user_id=? ORDER BY c.id""",
    ]
    if "pending" in records[0]:
        sql.append("""SELECT doc_id,fingerprint,owner,expires_at FROM document_uploads
                      WHERE user_id=? ORDER BY fingerprint""")
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert not conn.execute("PRAGMA foreign_key_check").fetchone()
        return [conn.execute(query, (row["user"],)).fetchall() for row in records for query in sql]
    finally:
        conn.close()


async def exercise(folder, commit):
    import bookmark_export
    import bookmark_store
    import db
    import document_store
    import rag
    import session_store
    import upload_index
    from deploy.sqlite_snapshot import snapshot as copy_database

    for module in ("db.py", "rag.py", *(["upload_index.py"] if commit == DEDUP else [])):
        raw = subprocess.check_output(["git", "show", f"{commit}:backend/{module}"], cwd=ROOT)
        (folder / module).write_bytes(raw)
    path = folder / "fixture.db"
    subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--seed"],
                   cwd=folder, env=dict(os.environ, DB_PATH=str(path)), check=True)
    records = json.loads((folder / "fixture.json").read_text(encoding="utf-8"))
    original = path
    before = snapshot(original, records)
    saved = copy_database(original, folder / "snapshot.db")
    path = copy_database(saved, folder / "rehearsal" / "restored.db")
    assert before == snapshot(path, records)
    for _ in range(2):
        db.init_db(path)
        assert before == snapshot(path, records)
    _, endpoint, model = rag.get_embedding_config()
    with patch.object(rag, "embed_texts") as embed:
        for i, row in enumerate(records):
            user, sid, key = row["user"], row["session"], row["doc"]
            other = records[1 - i]["user"]
            assert not db.get_messages(sid, user_id=other, db_path=path)
            assert db.get_user_usage(user, path)["total_tokens"] == 17
            assert session_store.document_references(user, key, db_path=path)["answers"] == 1
            assert session_store.document_references(other, key, db_path=path) is None
            assert db.get_messages(sid, user_id=user, db_path=path)[-1]["sources"][0]["doc_id"] == key
            assert document_store.read_chunks(other, key, endpoint=endpoint, model=model, db_path=path) is None
            doc = document_store.read_chunks(user, key, endpoint=endpoint, model=model, db_path=path)["document"]
            note = bookmark_store.create(user, key, 1, f"旧资料备注 {i}", db_path=path)
            assert bookmark_store.locate(user, key, 1, db_path=path) == note
            assert bookmark_store.search(other, query=note["note"], db_path=path)["total"] == 0
            assert session_store.document_references(user, key, db_path=path)["note_count"] == 1
            groups = document_store.duplicate_groups(user, path)["groups"]
            if commit == DEDUP:
                assert doc["index_compatible"] and row["copy"] == key and groups == []
                copy = await rag.ingest_document(user, "new.txt", TEXT, db_path=path)
                assert copy["reused"] and copy["id"] == key
                with db.get_conn(path) as conn:
                    receipt = conn.execute(
                        "SELECT upload_id FROM document_uploads WHERE user_id=? AND fingerprint=?",
                        (user, row["pending"]),
                    ).fetchone()[0]
                    assert receipt and upload_index.get_status(conn, user, receipt)["status"] == "pending"
                    assert upload_index.get_status(conn, other, receipt) is None
            else:
                assert not doc["index_compatible"] and row["copy"] != key
                assert len(groups) == 1 and set(groups[0]) == {key, row["copy"]}
                hits = await rag.hybrid_search(user, "AX-928", db_path=path)
                assert hits and all(h["match_mode"] == "keyword" for h in hits)
        embed.assert_not_awaited()
    db.init_db(path)
    for i, row in enumerate(records):
        notes = bookmark_store.search(row["user"], db_path=path)
        assert [n["note"] for n in notes["bookmarks"]] == [f"旧资料备注 {i}"]
        info = bookmark_export.preview(row["user"], db_path=path)
        assert info["total"] == info["note_count"] == info["document_count"] == 1
        result = bookmark_export.prepare(row["user"], format="json", plan_id=info["plan_id"],
                                         include_notes=True, db_path=path)
        with result._file as f:
            item, = json.load(f)["bookmarks"]
        assert item["note"] == f"旧资料备注 {i}" and "content" not in item and "doc_id" not in item
    assert before == snapshot(path, records)
    assert before == snapshot(original, records) == snapshot(saved, records)
    print(f"PASS {commit[:7]}: 2 owners, backup + restore, old columns and vectors identical, references, private notes and export, "
          f"ownership and {'lease + reuse' if commit == DEDUP else 'duplicates + keyword fallback'}, 0 embeddings")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请勿关闭断言")
    os.environ.update(EMBEDDING_MODEL="local", EMBEDDING_REVISION="", EMBEDDING_API_KEY="offline",
                      EMBEDDING_BASE_URL="https://example.invalid/", PYTHON_DOTENV_DISABLED="1")
    if sys.argv[1:] == ["--seed"]:
        fixture = Path.cwd() / "fixture.db"
        if (not (Path.cwd() / "rag.py").is_file() or os.environ.get("DB_PATH") != str(fixture)
                or fixture.exists() or fixture.is_symlink()):
            raise SystemExit("仅供临时目录中的生成子进程调用")
        asyncio.run(seed(Path.cwd()))
    else:
        sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
        for ref in (MAIN, DEDUP):
            status = subprocess.run(["git", "cat-file", "-e", ref + "^{commit}"], cwd=ROOT, capture_output=True)
            if status.returncode:
                raise SystemExit(f"当前目录缺少 {ref[:7]}，请在含完整历史的交接分支中运行")
            with tempfile.TemporaryDirectory() as tmp:
                asyncio.run(exercise(Path(tmp), ref))
