"""Git 索引大小检查。默认只查待提交变更，CI 用 --all 覆盖整个跟踪树。"""

import argparse
import os
from pathlib import Path
import subprocess
import sys

MAX_BYTES = 20 * 1024
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml"}
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".woff2"}
SKIP_PREFIXES = ("frontend/dist/", "evals/dataset.json")


def should_skip(rel_path: str) -> bool:
    p = Path(rel_path)
    return (p.name in SKIP_NAMES or p.suffix.lower() in SKIP_SUFFIXES
            or rel_path.startswith(SKIP_PREFIXES))


def check(*, all_files: bool) -> list[tuple[str, int]]:
    root = os.fsdecode(subprocess.check_output(["git", "rev-parse", "--show-toplevel"]).rstrip(b"\n"))

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    changed = None
    if not all_files:
        changed = set(git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMRT").split(b"\0"))
    items = []
    for entry in git("ls-files", "--stage", "-z").split(b"\0"):
        if not entry:
            continue
        metadata, path = entry.split(b"\t", 1)
        mode, oid, stage = metadata.split()
        if mode == b"160000" or stage != b"0" or (changed is not None and path not in changed):
            continue
        name = os.fsdecode(path)
        if not should_skip(name):
            items.append((name, oid))

    # 查实际将要提交的 blob，未暂存的同名文件不会干扰判断。
    if not items:
        return []
    sizes = subprocess.check_output(
        ["git", "cat-file", "--batch-check=%(objectsize)"], cwd=root,
        input=b"".join(oid + b"\n" for _, oid in items),
    ).splitlines()
    return [(name, int(size)) for (name, _), size in zip(items, sizes, strict=True)
            if int(size) > MAX_BYTES]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="检查所有 Git 已跟踪的源文件")
    args = parser.parse_args()
    oversized = check(all_files=args.all)
    if oversized:
        print("以下源码文件超过 20 KiB，请按职责拆分后再提交。")
        for rel, size in oversized:
            print(f"  {rel}  {size / 1024:.1f} KiB")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
