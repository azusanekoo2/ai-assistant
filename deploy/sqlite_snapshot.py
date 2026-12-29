"""AI 助手 SQLite 在线快照。只读打开输入，验证副本后才发布新文件。"""

import argparse
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import sys
import tempfile
import time

PROJECT = Path(__file__).resolve().parents[1]
KEEP = 7
NAME = re.compile(r"chat-[0-9]{8}-[0-9]{6}(?:-[0-9]{6}-[0-9a-f]{8})?\.db")
SIDECARS = ("-wal", "-shm", "-journal")


def open_source(path):
    path = Path(path)
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("未找到非空数据库文件")
    # 不用 immutable，在线库的已提交数据可能仍在 WAL。
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def verify(path):
    with closing(open_source(path)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"sessions", "messages"}.issubset(names):
            raise ValueError("缺少知识助手会话表")
        if ("documents" in names) != ("doc_chunks" in names):
            raise ValueError("资料表与片段表不完整")
        if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("SQLite 完整性检查未通过")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("SQLite 外键检查未通过")


def _sidecars(path):
    return [path.with_name(path.name + suffix) for suffix in SIDECARS]


def _require_free(path):
    if any(item.exists() or item.is_symlink() for item in [path, *_sidecars(path)]):
        raise FileExistsError("目标或同名的 SQLite 日志已存在，请选用新路径")


def _sync_directory(directory):
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def snapshot(source, destination, *, timeout=300):
    """支持 WAL，使用新文件的独占发布，不覆盖原数据库、已有快照或未完成恢复。"""
    destination = Path(destination)
    _require_free(destination)
    deadline = time.monotonic() + timeout

    def progress(status, _remaining, _total):
        if status != sqlite3.SQLITE_DONE and time.monotonic() >= deadline:
            raise TimeoutError("在线复制耗时过长，本次快照未完成")

    with closing(open_source(source)) as src:
        destination.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd, raw = tempfile.mkstemp(prefix=".snapshot-", suffix=".db.part", dir=destination.parent)
        os.close(fd)
        temp = Path(raw)
        try:
            with closing(sqlite3.connect(temp)) as dst:
                src.backup(dst, pages=256, progress=progress, sleep=0.05)
                mode = dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
                if mode.lower() != "delete":
                    raise ValueError("无法生成独立的数据库文件")
            verify(temp)
            with temp.open("rb") as handle:
                os.fsync(handle.fileno())
            _require_free(destination)
            # 同目录硬链接提供原子、排他的文件创建。目标已存在时不会改写。
            os.link(temp, destination)
            _sync_directory(destination.parent)
        finally:
            for item in [temp, *_sidecars(temp)]:
                item.unlink(missing_ok=True)
    return destination


def rotate(directory, newest, keep=KEEP):
    """只在成功备份后保留最近 7 个由本工具或旧脚本命名的独立快照。"""
    if keep < 1:
        raise ValueError("至少保留一份快照")
    candidates = []
    for file in directory.iterdir():
        if not NAME.fullmatch(file.name) or file == newest:
            continue
        try:
            info = file.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            continue
        if any(f.exists() or f.is_symlink() for f in _sidecars(file)):
            continue
        candidates.append((info.st_mtime_ns, file))
    for _, file in sorted(candidates, reverse=True)[keep - 1:]:
        file.unlink(missing_ok=True)
    _sync_directory(directory)


def backup(project=PROJECT):
    source = project / "data" / "chat.db"
    if not source.is_file():
        print(f"[跳过] 未找到数据库文件 {source}")
        return None
    directory = project / "backups"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    filename = f"chat-{stamp}-{secrets.token_hex(4)}.db"
    result = snapshot(source, directory / filename)
    rotate(directory, result)
    print(f"[OK] SQLite 快照和完整性校验完成 {result}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("backup", help="备份项目 data/chat.db 到 backups 目录，保留 7 份")
    check = commands.add_parser("verify", help="只读检查库结构、完整性与外键")
    check.add_argument("source", type=Path)
    restore = commands.add_parser("restore", help="恢复到全新路径，不切换正在运行的数据库")
    restore.add_argument("source", type=Path)
    restore.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "backup":
            backup()
        elif args.action == "verify":
            verify(args.source)
            print("[OK] 数据库完整性与外键校验通过")
        else:
            target = snapshot(args.source, args.destination)
            print(f"[OK] 已校验并恢复到新文件 {target}")
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
