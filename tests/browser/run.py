"""构建后运行的 Chromium 离线集成测试。可传 --full-wait 验证实际 15 秒等待。"""

import argparse
import asyncio
from collections import Counter
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from tests.fake_chat import OfflineChat
from tests.browser.anchors import verify_anchors
from tests.browser.bookmark_export import verify_bookmark_export
from tests.browser.bookmarks import verify_bookmark_errors, verify_bookmarks
from tests.browser.comparison import verify_comparison
from tests.browser.upload_jobs import verify_queue_logout, verify_reused_navigation, verify_upload_batch
from tests.browser.duplicate_pages import verify_duplicate_pages
from tests.browser.duplicates import verify_duplicates
from tests.browser.encoding import verify_text_encodings
from tests.browser.focus import verify_focus
from tests.browser.markdown import verify_images
from tests.browser.rebuild import verify_rebuild
from tests.browser.registration import verify_registration
from tests.browser.passages import verify_passages
from tests.browser.pdf_pages import verify_pdf_pages
from tests.browser.word import verify_word
from tests.browser.text_draft import verify_text_draft, verify_text_guards
from tests.browser.library_chat import verify_library_chat, verify_library_chat_guards, verify_library_evidence
from tests.browser.history import verify_history
from tests.browser.import_review import (
    verify_import_review, verify_review_async, verify_review_guards, verify_review_mobile,
)
from tests.browser.groups import verify_groups
from tests.browser.selected_passages import verify_selected_guards, verify_selected_passages
from tests.browser.session_export import verify_export
from tests.browser.sessions import verify_sessions
from tests.browser.session_pages import verify_session_pages
from tests.browser.streaming import verify_streaming
from tests.browser.library import verify_library, verify_keyword, verify_semantic
from tests.browser.library_pages import (
    verify_library_edits, verify_library_filters, verify_library_pages, verify_library_scope_guards,
)


class OfflineEmbeddings:
    def __init__(self):
        self.calls = Counter()
        self.started = {}
        self.gates = {}
        self.failed = set()

    def block(self, key):
        self.started[key] = threading.Event()
        self.gates[key] = threading.Event()

    async def __call__(self, texts, *, on_batch=None, staging=None):
        import rag
        key = texts[0]
        self.calls[key] += 1
        if on_batch:
            await on_batch(min(len(texts), rag.EMBED_BATCH_SIZE))
        if key in self.started:
            self.started[key].set()
            async with asyncio.timeout(60):
                while not self.gates[key].is_set():
                    await asyncio.sleep(0.02)
        if key in self.failed:
            raise OSError("mock provider unavailable")
        return [[1.0, 2.0] for _ in texts], rag.get_embedding_config()[2]


@contextmanager
def offline_server(full_wait):
    dist = ROOT / "frontend" / "dist"
    if not (dist / "index.html").exists():
        raise SystemExit("请先在 frontend 运行 npm run build")
    with tempfile.TemporaryDirectory() as folder, socket.socket() as sock:
        os.environ.update(
            DB_PATH=str(Path(folder) / "ephemeral.db"),
            STATIC_DIR=str(dist),
            EMBEDDING_API_KEY="offline",
            DEEPSEEK_API_KEY="",
            JWT_SECRET_KEY=secrets.token_urlsafe(32),
            PYTHON_DOTENV_DISABLED="1",
            REGISTRATION_MODE="open",
            REGISTRATION_INVITE_CODE="",
        )
        import main
        import rag
        import upload_index

        embed = OfflineEmbeddings()
        if not full_wait:
            rag.WAIT_SECONDS = 0.1
            upload_index.RETRY_SECONDS = 1
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        # 跳过外部 MCP 启动，全程使用临时 SQLite 和内存模拟服务。
        config = uvicorn.Config(main.app, log_level="error", lifespan="off", ws="none")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        with patch.object(rag, "embed_texts", embed), patch.object(
            main, "get_deepseek_client", return_value=(OfflineChat(), "offline")
        ):
            thread.start()
            try:
                deadline = time.monotonic() + 10
                while not server.started:
                    if not thread.is_alive() or time.monotonic() >= deadline:
                        raise RuntimeError("临时服务未能启动")
                    time.sleep(0.02)
                yield f"http://127.0.0.1:{port}", embed
            finally:
                for event in embed.gates.values():
                    event.set()
                server.should_exit = True
                thread.join(10)
                assert not thread.is_alive()


def send(tab, name, data):
    tab.locator('input[type="file"]').set_input_files({
        "name": name, "mimeType": "text/plain", "buffer": data.encode(),
    })


def count(tab, number):
    expect(tab.get_by_text(f"文档资料（{number}）", exact=True)).to_be_visible()


def register(tab, name, password):
    tab.get_by_role("button", name="注册", exact=True).click()
    tab.locator("#auth-username").fill(name)
    tab.locator("#auth-password").fill(password)
    tab.locator("#auth-confirm").fill(password)
    tab.get_by_role("button", name="注册并进入").click()
    count(tab, 0)


def check_uploads(context, base, embed, full_wait, capture):
    owner = context.new_page()
    owner.goto(base)
    register(owner, "alice", secrets.token_hex(8))
    send(owner, "one.txt", "hello")
    count(owner, 1)
    send(owner, "two.md", "hello")
    expect(owner.get_by_text("内容已存在", exact=False)).to_be_visible()
    expect(owner.get_by_title("删除文档")).to_have_count(1)
    owner.get_by_title("删除文档").click()
    owner.get_by_role("button", name="确认删除").click()
    count(owner, 0)
    send(owner, "two.md", "hello")
    count(owner, 1)
    assert embed.calls["hello"] == 2

    second = context.new_page()
    second.goto(base)
    count(second, 1)
    posts, polls = [], []

    def track(req):
        if req.method == "POST" and req.url.endswith("/api/documents"):
            posts.append(req)
        if "/api/documents/uploads/" in req.url:
            polls.append(req)

    second.on("request", track)
    embed.block("shared")
    send(owner, "值班手册.txt", "shared")
    assert embed.started["shared"].wait(5)
    start = time.monotonic()
    send(second, "renamed.md", "shared")
    waiting = second.get_by_text("相同文档正在处理", exact=False)
    expect(waiting).to_be_visible(timeout=23_000)
    elapsed = time.monotonic() - start
    if full_wait:
        assert elapsed >= 14.9
    capture(second, "upload-wait")
    with second.expect_response(lambda r: "/uploads/" in r.url, timeout=10_000) as response:
        embed.gates["shared"].set()
    document = response.value.json()["document"]
    count(owner, 2)
    count(second, 2)
    expect(second.get_by_text("内容已存在", exact=False)).to_be_visible()
    assert embed.calls["shared"] == len(posts) == 1
    assert polls and all(r.method == "GET" for r in polls)
    assert document["reused"] and document["filename"] == "值班手册.txt"
    import db
    docs = db.list_documents(db.get_user_by_username("alice")["id"])
    assert [doc["id"] for doc in docs if doc["filename"] == "值班手册.txt"] == [document["id"]]
    print(f"PASS rename, delete, re-upload, two tabs 409 after {elapsed:.2f}s, one embedding", flush=True)

    # 后续错误路径使用短等待，真实的轮询代码不变。
    import rag
    import upload_index
    rag.WAIT_SECONDS = 0.1
    upload_index.RETRY_SECONDS = 1
    embed.block("fails")
    embed.failed.add("fails")
    send(owner, "报表.txt", "fails")
    assert embed.started["fails"].wait(5)
    send(second, "copy.txt", "fails")
    expect(waiting).to_be_visible()
    embed.gates["fails"].set()
    expect(second.get_by_text("任务已结束", exact=False)).to_be_visible()
    embed.failed.clear()
    second.get_by_role("button", name="重新上传").click()
    count(second, 3)
    assert embed.calls["fails"] == 2
    owner.get_by_title("关闭提示").click()
    embed.block("switch")
    send(owner, "old-user.txt", "switch")
    assert embed.started["switch"].wait(5)
    send(second, "old-copy.txt", "switch")
    expect(waiting).to_be_visible()
    second.get_by_text("停止等待", exact=True).click()
    expect(second.get_by_text("继续查询")).to_be_visible()
    with second.expect_response(lambda r: "/uploads/" in r.url) as resumed:
        second.get_by_text("继续查询").click()
    assert resumed.value.json() == {"status": "pending"}
    assert len(posts) == 4
    second.get_by_title("退出登录").click()
    expect(owner.get_by_text("登录知识助手")).to_be_visible()
    before = len(polls)
    register(second, "bob", secrets.token_hex(8))
    count(owner, 0)
    embed.gates["switch"].set()
    second.wait_for_timeout(1300)
    assert len(polls) == before
    for tab in (owner, second):
        count(tab, 0)
        expect(tab.locator("body")).not_to_contain_text("old-")
        expect(tab.locator("body")).not_to_contain_text("值班手册")
    print("PASS provider failure, manual retry, pause, resume, logout + account switch", flush=True)
    return owner, second


def verify_recovery(owner, second, embed, capture):
    for tab in (owner, second):
        tab.reload()
        count(tab, 2)
    files, lookups = [], []

    def record(req):
        if req.method == "POST" and req.url.endswith("/api/documents"):
            files.append(req)
        if req.url.endswith("/api/documents/preflight"):
            lookups.append(req)

    for tab in (owner, second):
        tab.on("request", record)
    text = "z" * (300 * 1024)
    key = text[:500]
    embed.block(key)
    with owner.expect_response(lambda r: r.url.endswith("/api/documents") and r.request.method == "POST") as receipt:
        send(owner, "大文件.txt", text)
    assert receipt.value.status == 202
    assert embed.started[key].wait(5)
    send(second, "改名副本.md", text)
    expect(second.get_by_text("相同文档正在处理", exact=False)).to_be_visible()
    owner.reload()
    expect(owner.get_by_role("progressbar")).to_have_attribute("value", "32")
    capture(owner, "upload-progress")
    embed.gates[key].set()
    count(owner, 3)
    count(second, 3)
    expect(second.get_by_text("内容已存在", exact=False)).to_be_visible()
    with owner.expect_response(lambda r: r.url.endswith("/api/documents/preflight")) as hit:
        send(owner, "第三次.txt", text)
    assert hit.value.json()["status"] == "completed"
    expect(owner.get_by_text("内容已存在", exact=False)).to_be_visible()
    assert len(files) == 1 and len(lookups) == 3 and embed.calls[key] == 1
    assert all(len(r.post_data_buffer) < 180 for r in lookups)
    print("PASS 3 x 300 KiB, 1 file POST, 3 small digest checks, 1 job, recovery on reload", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--full-wait", action="store_true")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()

    def capture(page, name):
        if args.screenshots:
            args.screenshots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=args.screenshots / (name + ".png"))

    with offline_server(args.full_wait) as (base, embed), sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"), headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
        errors = []
        context.on("page", lambda page: page.on("pageerror", lambda err: errors.append(str(err))))
        context.set_default_timeout(7500)

        @contextmanager
        def isolated(name):
            # 每组流程使用独立的登录态。显式创建 context，便于模拟多个同账号标签页。
            own = browser.new_context(
                viewport={"width": 1280, "height": 800}, has_touch=name in ("comparison", "bookmarks", "selected-passages", "import-mobile", "library-filters", "pdf-pages", "bookmark-export", "word", "draft-guards", "library-chat"),
            )
            own.on("page", lambda page: page.on("pageerror", lambda err: errors.append(str(err))))
            own.set_default_timeout(7500)
            page = own.new_page()
            try:
                yield page
            except Exception:
                if not page.is_closed():
                    capture(page, f"failed-{name}")
                raise
            finally:
                own.close()

        try:
            verify_registration(browser, base, capture)
            other, tab = check_uploads(context, base, embed, args.full_wait, capture)
            verify_library(tab, embed, capture)
            verify_recovery(tab, other, embed, capture)
            verify_keyword(tab, embed, capture)
            verify_semantic(tab, embed, capture)
            with isolated("library-pages") as page:
                verify_library_pages(page, base, register, embed, capture)
            with isolated("upload-batch") as page:
                verify_upload_batch(page, base, register, embed, capture)
            with isolated("upload-reused") as page:
                verify_reused_navigation(page, base, register, embed, capture)
            with isolated("upload-logout") as page:
                verify_queue_logout(page, base, register, embed, capture)
            with isolated("duplicate-pages") as page:
                verify_duplicate_pages(page, base, register, embed, capture)
            with isolated("library-filters") as page:
                verify_library_filters(page, base, register, embed, capture)
            with isolated("library-guards") as page:
                verify_library_scope_guards(page, base, register, embed, capture)
            with isolated("library-edits") as page:
                verify_library_edits(page, base, register, embed, capture)
            with isolated("word") as page:
                verify_word(page, base, register, embed, capture)
            with isolated("pdf-pages") as page:
                verify_pdf_pages(page, base, register, embed, capture)
            with isolated("encoding") as page:
                verify_text_encodings(page, base, register, embed, capture)
            with isolated("import-review") as page:
                verify_import_review(page, base, register, embed, capture)
            with isolated("import-guards") as page:
                verify_review_guards(page, base, register, embed, capture)
            with isolated("import-mobile") as page:
                verify_review_mobile(page, base, register, embed, capture)
            with isolated("import-async") as page:
                verify_review_async(page, base, register, embed, capture)
            with isolated("library-chat") as page:
                verify_library_chat(page, base, register, embed, capture)
            with isolated("library-chat-guards") as page:
                verify_library_chat_guards(page, base, register, embed, capture)
            with isolated("library-chat-evidence") as page:
                verify_library_evidence(page, base, register, capture)
            with isolated("draft") as page:
                verify_text_draft(page, base, register, embed, capture)
            with isolated("draft-guards") as page:
                verify_text_guards(page, base, register, embed, capture)
            with isolated("history") as page:
                verify_history(page, base, register, capture)
            with isolated("streaming") as page:
                verify_streaming(page, base, register, capture)
            with isolated("focus") as page:
                verify_focus(page, base, register, embed, capture)
                verify_images(page, capture)
                verify_duplicates(page, embed, capture)
            with isolated("anchor") as page:
                verify_anchors(page, base, register, capture)
            with isolated("passages") as page:
                verify_passages(page, base, register, embed, capture)
            with isolated("bookmarks") as page:
                verify_bookmarks(page, base, register, embed, capture)
            with isolated("selected-passages") as page:
                verify_selected_passages(page, base, register, embed, capture)
            with isolated("selected-guards") as page:
                verify_selected_guards(page, base, register, embed, capture)
            with isolated("bookmark-export") as page:
                verify_bookmark_export(page, base, register, embed, capture)
            with isolated("bookmark-errors") as page:
                verify_bookmark_errors(page, base, register, embed, capture)
            with isolated("comparison") as page:
                verify_comparison(page, base, register, embed, capture)
            with isolated("rebuild") as page:
                verify_rebuild(page, base, register, embed, capture)
            with isolated("sessions") as page:
                verify_sessions(page, base, register, capture)
            with isolated("session-pages") as page:
                verify_session_pages(page, base, register, capture)
            with isolated("export") as page:
                verify_export(page, base, register, embed, capture)
            verify_groups(browser, base, register, embed, capture)
            assert not errors, errors
        except Exception:
            for idx, page in enumerate(context.pages):
                capture(page, f"failed-{idx}")
            print("page errors:", errors)
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
