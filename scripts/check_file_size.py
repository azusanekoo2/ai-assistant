"""Git 提交前文件大小钩子：拦截超过 20 KB（约 5,000 token）的源码文件，防止上下文膨胀。"""

from pathlib import Path
import subprocess
import sys

MAX_BYTES = 20 * 1024  # 20 KB ≈ 5,000 tokens
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml"}
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".woff2"}
SKIP_PREFIXES = ("frontend/dist/", "evals/dataset.json")


def should_skip(rel_path: str) -> bool:
    p = Path(rel_path)
    if p.name in SKIP_NAMES:
        return True
    if p.suffix.lower() in SKIP_SUFFIXES:
        return True
    return any(rel_path.startswith(prefix) for prefix in SKIP_PREFIXES)


def main() -> int:
    root = Path(
        subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    )

    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()

    oversized: list[tuple[str, int]] = []
    for rel in staged:
        if should_skip(rel):
            continue
        full = root / rel
        if full.is_file():
            size = full.stat().st_size
            if size > MAX_BYTES:
                oversized.append((rel, size))

    if oversized:
        print("[pre-commit 拦截] 以下待提交源码文件超过 20 KB（约 5,000 token），请按功能拆分后再提交：")
        for rel, size in oversized:
            print(f"  - {rel}: {size / 1024:.1f} KB（上限 20.0 KB）")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
