"""批量提交控制、资料复用和跨页面定位，使用本机测试服务器和临时数据库。"""

import secrets

from playwright.sync_api import expect

from tests.browser.import_review import file
from tests.browser.library_pages import button, seed, title

KEYWORD = "**/api/documents/keyword"


def verify_upload_batch(tab, base, register, embed, capture):
    import db

    tab.goto(base)
    register(tab, "batch_controls", secrets.token_hex(8))
    owner = db.get_user_by_username("batch_controls")["id"]
    before = sum(embed.calls.values())
    tab.get_by_title("查看或选择资料").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    panel.get_by_label("新文件仅按关键词导入", exact=True).check()
    files = panel.locator('input[type="file"]')
    jobs = panel.get_by_role("region", name="导入任务")
    held, posts = [], []
    tab.on("request", lambda r: posts.append(r) if r.url.endswith("/api/documents/keyword") else None)
    tab.route(KEYWORD, lambda route: held.append(route))
    batch = [file(f"待办{i}.txt", f"每日待办 {i}") for i in range(7)]
    files.set_input_files(batch + [file("空的.md", b"")])
    button(jobs, "暂停后续提交").click()
    expect(jobs).to_contain_text("进行中 2 · 待提交 5 · 需处理 1")
    expect(jobs).to_contain_text("任务 1–4 / 8")
    assert len(held) == 2
    button(jobs, "下一页任务").click()
    expect(jobs).to_contain_text("任务 5–8 / 8")
    expect(jobs.get_by_role("alert")).to_contain_text("文件为空")
    button(jobs, "只看需处理").click()
    expect(jobs.get_by_title("待办6.txt")).to_have_count(0)
    button(jobs, "查看全部任务").click()
    expect(jobs.get_by_title("待办0.txt")).to_be_visible()
    for route in list(held):
        route.continue_()
    expect(jobs).to_contain_text("待提交 5 · 已完成 2 · 需处理 1")
    assert len(posts) == 2 and len(db.list_documents(owner)) == 2
    panel.get_by_title("关闭资料库").click()
    sidebar = tab.locator("aside").get_by_role("region", name="导入任务")
    expect(sidebar).to_contain_text("已暂停后续提交")
    button(sidebar, "取消待提交任务").click()
    button(sidebar, "保持暂停").click()
    tab.get_by_title("打开资料库").click()
    button(jobs, "取消待提交任务").click()
    files.set_input_files(file("新增.md", "稍后添加"))
    expect(jobs).to_contain_text("新加入的任务仍暂停")
    tab.set_viewport_size({"width": 320, "height": 568})
    confirm = button(jobs, "确认取消 5 项")
    confirm.scroll_into_view_if_needed()
    expect(confirm).to_be_in_viewport()
    assert jobs.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    capture(tab, "batch-pause-mobile")
    confirm.click()
    expect(jobs.get_by_title("新增.md")).to_be_visible()
    expect(jobs).to_contain_text("待提交 1")
    assert len(posts) == 2
    tab.unroute(KEYWORD)
    button(jobs, "继续提交").click()
    expect(panel.get_by_label("选择 新增.md")).to_be_visible()
    expect(jobs).to_contain_text("文件为空")
    jobs.get_by_title("关闭提示").click()
    expect(jobs).to_have_count(0)
    assert len(posts) == 3
    assert {doc["filename"] for doc in db.list_documents(owner)} == {"待办0.txt", "待办1.txt", "新增.md"}

    tab.set_viewport_size({"width": 1280, "height": 800})
    files.set_input_files([file(f"同一内容{i}.md", "稍后添加") for i in range(6)])
    expect(jobs).to_contain_text("已复用 6")
    expect(button(jobs, "查看已复用资料")).to_have_count(4)
    capture(tab, "batch-reuse")
    button(jobs, "关闭复用提示").click()
    expect(jobs).to_have_count(0)
    assert len(posts) == 9 and len(db.list_documents(owner)) == 3
    assert sum(embed.calls.values()) == before
    print("PASS bounded tasks, pause, resume, cancel snapshot, invalid file, later arrival, mobile, reuse notices", flush=True)


def verify_reused_navigation(tab, base, register, embed, capture):
    import db

    uid = seed(tab, base, register, "reused_target", "reused-")
    before = sum(embed.calls.values())
    content = "超过第一页的原文件，编号 ABC-395。"
    original = "历史材料.md"
    tab.get_by_title("查看或选择资料").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    panel.get_by_label("新文件仅按关键词导入", exact=True).check()
    panel.locator('input[type="file"]').set_input_files(file(original, content))
    expect(panel.get_by_label("选择 " + original)).to_be_visible()
    with db.get_conn() as conn:
        changed = conn.execute("UPDATE documents SET created_at=? WHERE user_id=? AND filename=?",
                               ("2000-01-01T01:00:00+00:00", uid, original))
        assert changed.rowcount == 1
    tab.reload()
    expect(tab.get_by_text("文档资料（98）")).to_be_visible()
    expect(tab.locator("aside").get_by_title(original)).to_have_count(0)
    tab.get_by_title("查看或选择资料").click()
    panel.get_by_label("新文件仅按关键词导入", exact=True).check()
    files = panel.locator('input[type="file"]')
    search = panel.get_by_label("搜索文件名或正文", exact=True)
    search.fill("每日巡检 024")
    expect(panel.get_by_role("heading", name=title(24), exact=True)).to_be_visible()
    panel.get_by_label("选择 " + title(24), exact=True).check()
    files.set_input_files(file("另存的副本.txt", content.encode("utf-16")))
    open_reused = button(panel, "查看已复用资料")
    expect(open_reused).to_be_visible()
    expect(panel.get_by_text("内容已存在", exact=False)).to_contain_text(original)
    open_reused.click()
    expect(search).to_have_value("")
    expect(panel.get_by_role("heading", name=original, exact=True)).to_be_visible()
    expect(panel.get_by_text(content, exact=True)).to_be_visible()
    expect(button(panel, "用所选资料提问")).to_be_enabled()
    capture(tab, "reuse-offpage")
    panel.get_by_title("关闭资料库").click()
    button(tab.locator("aside"), "查看已复用资料").click()
    expect(panel.get_by_role("heading", name=original, exact=True)).to_be_visible()
    expect(panel.get_by_text(content, exact=True)).to_be_visible()
    tab.set_viewport_size({"width": 320, "height": 568})
    expect(panel.get_by_role("heading", name=original, exact=True)).to_be_in_viewport()
    panel.get_by_title("返回列表").click()
    open_reused.click()
    expect(panel.get_by_text(content, exact=True)).to_be_visible()
    capture(tab, "reuse-offpage-mobile")
    assert len(db.list_documents(uid)) == 98 and sum(embed.calls.values()) == before
    print("PASS reuse opens the original beyond page one from filter, sidebar or mobile without new storage", flush=True)


def verify_queue_logout(tab, base, register, embed, capture):
    before = sum(embed.calls.values())
    tab.goto(base)
    register(tab, "batch_before", secrets.token_hex(8))
    tab.get_by_title("查看或选择资料").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    panel.get_by_label("新文件仅按关键词导入", exact=True).check()
    held, seen = [], []
    tab.on("request", lambda r: seen.append(r) if r.url.endswith("/api/documents/keyword") else None)
    tab.route(KEYWORD, lambda route: held.append(route))
    panel.locator('input[type="file"]').set_input_files([file(f"私有文件{i}.txt", str(i)) for i in range(5)])
    button(panel, "暂停后续提交").click()
    panel.get_by_title("关闭资料库").click()
    expect(tab.locator("aside")).to_contain_text("待提交 3")
    assert len(held) == 2
    tab.get_by_title("退出登录").click()
    register(tab, "batch_after", secrets.token_hex(8))
    for route in held:
        route.fulfill(json={"id": "prior", "filename": "私有资料", "reused": True})
    tab.unroute(KEYWORD)
    tab.get_by_title("查看或选择资料").click()
    expect(panel).not_to_contain_text("私有")
    expect(panel.get_by_role("region", name="导入任务")).to_have_count(0)
    panel.get_by_label("新文件仅按关键词导入", exact=True).check()
    panel.locator('input[type="file"]').set_input_files(file("新账号.txt", "新的文本"))
    expect(panel.get_by_label("选择 新账号.txt")).to_be_visible()
    expect(panel.get_by_text("1 份", exact=True)).to_be_visible()
    expect(tab.locator("body")).not_to_contain_text("私有")
    assert len(seen) == 3 and sum(embed.calls.values()) == before
    print("PASS logout clears paused submissions and ignores previous owner's late reuse receipts", flush=True)
