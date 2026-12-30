"""同账号双页编辑、失效保护、分页搜索和触控打开原位置。"""

import re
import secrets
from playwright.sync_api import expect


def verify_bookmarks(tab, base, register, embed, capture):
    import bookmark_store
    import db
    import session_store

    tab.goto(base)
    register(tab, "bookmark_reader", secrets.token_hex(10))
    owner = db.get_user_by_username("bookmark_reader")["id"]
    before = sum(embed.calls.values())
    notes = [f"保养内容第 {n} 节" for n in range(1, 18)]
    notes[1] = "核对手册 A-52%_B 和安全规范后再开机。"
    notes[14] = "校验码 ABC-88，请记录结果。"
    unrelated = db.create_document_with_chunks(owner, "配件.md", 40, "old", ["仅配件"], [[1., 0.]])["id"]
    doc = db.create_document_with_chunks(owner, "操作规程.md", 440, "old", notes, [[1., 0.]] * 17)["id"]
    snapshot = db.get_all_chunks(owner)
    tab.reload()
    tab.get_by_title("查看或选择资料").click()
    library = tab.get_by_role("dialog", name="资料库", exact=True)
    editor = tab.locator('dialog[aria-labelledby="bookmark-editor"]')
    draft = editor.get_by_label("私人备注（可选）")
    listing = tab.get_by_role("dialog", name="我的收藏", exact=True)
    open_list = library.get_by_title("我的收藏")
    entries = listing.get_by_role("article")
    toggle = library.get_by_role("checkbox", name="选择 操作规程.md", exact=True)
    toggle.check()
    open_list.click()
    expect(listing).to_contain_text("还没有收藏")
    listing.get_by_title("关闭收藏").click()
    expect(library).to_contain_text("核对手册")
    library.get_by_title("收藏片段 2", exact=True).click()
    expect(editor).to_contain_text("操作规程.md")
    draft.fill("我自己的待办\n复查仪表 ☀")
    tab.keyboard.press("Escape")
    expect(editor).to_contain_text("放弃未保存的备注")
    editor.get_by_text("继续编辑").click()
    expect(draft).to_have_value("我自己的待办\n复查仪表 ☀")
    capture(tab, "bookmark-note")
    editor.get_by_role("button", name="保存收藏").click()
    expect(editor).to_have_count(0)
    mark = library.get_by_title("编辑片段 2 的收藏（有备注）")
    expect(mark).to_be_visible()
    assert bookmark_store.locate(owner, doc, 2)["note"] == "我自己的待办\n复查仪表 ☀"

    # 两个页面实际打开同一条收藏。首位提交生效，后提交者能先对照最新内容。
    mark.click()
    expect(draft).to_have_value("我自己的待办\n复查仪表 ☀")
    draft.fill("本页保留的备注")
    second = tab.context.new_page()
    errors = []
    second.on("pageerror", lambda error: errors.append(str(error)))
    second.goto(base)
    second.get_by_title("查看或选择资料").click()
    second.get_by_title("编辑片段 2 的收藏（有备注）").click()
    other = second.locator('dialog[aria-labelledby="bookmark-editor"]')
    other.get_by_label("私人备注（可选）").fill("别页刚更新的备注")
    other.get_by_role("button", name="保存修改").click()
    expect(other).to_have_count(0)
    editor.get_by_role("button", name="保存修改").click()
    expect(editor.get_by_role("alert")).to_contain_text("已更新")
    expect(draft).to_have_value("本页保留的备注")
    editor.get_by_text("核对最新收藏", exact=True).click()
    expect(editor).to_contain_text("别页刚更新的备注")
    expect(draft).to_have_value("本页保留的备注")
    capture(tab, "bookmark-conflict")
    editor.get_by_text("采用最新备注", exact=True).click()
    expect(draft).to_have_value("别页刚更新的备注")
    editor.get_by_title("关闭收藏编辑").click()
    expect(editor).to_have_count(0)
    assert bookmark_store.locate(owner, doc, 2)["revision"] == 2
    assert db.get_all_chunks(owner) == snapshot

    for pos in [1, 3, 4, 5, 6, 7, 8, 9, 15]:
        bookmark_store.create(owner, doc, pos, "重点 123" if pos == 15 else "")
    bookmark_store.create(owner, unrelated, 1, "备件")
    requests = []

    def record(req):
        if req.url.endswith("/api/bookmarks/search"):
            assert req.method == "POST"
            requests.append(req.post_data_json)

    tab.on("request", record)
    open_list.click()
    expect(entries).to_have_count(8)
    expect(listing).to_contain_text("1–8 / 11 条")
    listing.get_by_title("下一页收藏").click()
    expect(listing).to_contain_text("9–11 / 11 条")
    listing.get_by_label("仅所选 1 份资料").check()
    expect(listing).to_contain_text("1–8 / 10 条")
    assert requests[-1]["document_ids"] == [doc]
    listing.get_by_label("仅看有备注").check()
    expect(entries).to_have_count(2)
    expect(listing).not_to_contain_text("备件")
    capture(tab, "bookmarks")
    search = listing.get_by_label("搜索备注、文件名或原文", exact=True)
    search.fill("52%_b")
    expect(entries).to_have_count(1)
    expect(entries.locator("mark")).to_have_text("52%_B")
    assert requests[-1]["query"] == "52%_b"
    search.fill("重点")
    expect(entries).to_contain_text("校验码 ABC-88")
    entries.get_by_text("查看原文", exact=True).click()
    expect(listing).to_have_count(0)
    expect(library.get_by_title("编辑片段 15 的收藏（有备注）")).to_be_visible()
    expect(toggle).to_be_checked()
    library.get_by_title("上一页", exact=True).click()
    expect(library).to_contain_text("保养内容第 7 节")
    open_list.click()
    listing.get_by_label("搜索备注、文件名或原文", exact=True).fill("ABC-88")
    expect(entries).to_have_count(1)
    entries.get_by_text("查看原文", exact=True).click()
    expect(library).to_contain_text("校验码 ABC-88")

    # 触屏上取消收藏前有二次确认，不改动原文和同一份资料的其他收藏。
    tab.set_viewport_size({"width": 320, "height": 568})
    open_list.tap()
    search.fill("重点")
    expect(entries).to_have_count(1)
    assert listing.evaluate("d => [d,...d.querySelectorAll('header, article, section')].every(n => n.scrollWidth <= n.clientWidth)")
    capture(tab, "bookmarks-mobile")
    entries.get_by_title("编辑收藏").tap()
    expect(draft).to_have_value("重点 123")
    capture(tab, "bookmark-edit-mobile")
    editor.get_by_text("移除收藏", exact=True).tap()
    editor.get_by_text("确认移除", exact=True).tap()
    expect(listing).to_contain_text("没有符合条件的收藏")
    listing.get_by_title("关闭收藏").tap()
    expect(library.get_by_title("收藏片段 15", exact=True)).to_be_visible()
    assert db.get_all_chunks(owner) == snapshot
    assert not db.list_sessions(owner)
    # 确认删除后若有新修改，旧选择失效且必须再次确认。
    library.get_by_title("删除这份文档").tap()
    removal = tab.get_by_role("dialog", name="删除文档？")
    consent = removal.get_by_role("checkbox", name=re.compile("同时删除这份资料的 9 条收藏和 1 条备注"))
    remove = removal.get_by_role("button", name="确认删除")
    expect(remove).to_be_disabled()
    consent.check()
    second.get_by_title("编辑片段 2 的收藏（有备注）").click()
    other.get_by_label("私人备注（可选）").fill("删除确认后才保存的内容")
    other.get_by_role("button", name="保存修改").click()
    expect(other).to_have_count(0)
    remove.tap()
    expect(removal.get_by_role("alert")).to_contain_text("收藏已变化")
    expect(consent).not_to_be_checked()
    expect(remove).to_be_disabled()
    capture(tab, "bookmark-delete-mobile")
    assert session_store.document_references(owner, doc)["bookmark_count"] == 9
    assert db.get_all_chunks(owner) == snapshot
    assert not errors, errors
    second.close()
    consent.check()
    remove.tap()
    expect(removal).to_have_count(0)
    expect(library).to_contain_text("部分所选资料已失效")
    assert bookmark_store.search(owner)["total"] == 1
    assert [d["id"] for d in db.list_documents(owner)] == [unrelated]
    assert sum(embed.calls.values()) == before
    print("PASS private bookmarks, dual-tab conflicts, versioned deletion, search, touch and precise jumps", flush=True)


def verify_bookmark_errors(tab, base, register, embed, capture):
    """读取、写入失败、迟到搜索和跨账号退出时不留下上一账号的备注。"""
    import bookmark_store
    import db

    tab.goto(base)
    register(tab, "bookmark_recovery", secrets.token_hex(10))
    owner = db.get_user_by_username("bookmark_recovery")["id"]
    doc = db.create_document_with_chunks(owner, "日程.md", 31, "old", ["任务甲", "任务乙"], [[1.], [1.]])["id"]
    mark = bookmark_store.create(owner, doc, 1, "待办甲")
    before = sum(embed.calls.values())
    tab.reload()
    tab.get_by_title("查看或选择资料").click()
    tab.route("**/chunks/1/bookmark", lambda r: r.fulfill(status=503), times=1)
    tab.get_by_title("编辑片段 1 的收藏（有备注）").click()
    editor = tab.locator('dialog[aria-labelledby="bookmark-editor"]')
    draft = editor.get_by_label("私人备注（可选）")
    save = editor.get_by_role("button", name="保存修改")
    expect(editor.get_by_role("alert")).to_be_visible()
    expect(draft).to_have_count(0)
    editor.get_by_text("重试", exact=True).click()
    expect(draft).to_have_value("待办甲")
    draft.fill("文" * 2000 + "📌")
    expect(editor.get_by_role("alert")).to_contain_text("删减 1 个字符")
    expect(save).to_be_disabled()
    draft.fill("📌" * 2000)
    expect(editor).to_contain_text("2000 / 2000")
    expect(save).to_be_enabled()
    draft.fill("草稿留在当前页面")
    tab.route("**/api/bookmarks/" + mark["id"], lambda r: r.fulfill(status=503), times=1)
    save.click()
    expect(editor.get_by_role("alert")).to_contain_text("保存收藏失败")
    expect(draft).to_have_value("草稿留在当前页面")
    assert bookmark_store.locate(owner, doc, 1)["note"] == "待办甲"
    bookmark_store.update(owner, mark["id"], 1, "")
    editor.get_by_text("核对最新收藏").click()
    expect(editor).to_contain_text("没有备注")
    expect(draft).to_have_value("草稿留在当前页面")
    editor.get_by_text("采用最新备注", exact=True).click()
    editor.get_by_title("关闭收藏编辑").click()
    expect(tab.get_by_title("编辑片段 1 的收藏", exact=True)).to_be_visible()
    bookmark_store.create(owner, doc, 2, "待办乙")
    route = "**/api/bookmarks/search"
    tab.route(route, lambda r: r.fulfill(status=503), times=1)
    tab.get_by_title("我的收藏").click()
    listing = tab.get_by_role("dialog", name="我的收藏", exact=True)
    listing.get_by_text("重试", exact=True).click()
    expect(listing.get_by_role("article")).to_have_count(2)
    held = []
    tab.route(route, lambda r: held.append(r), times=1)
    search = listing.get_by_label("搜索备注、文件名或原文", exact=True)
    with tab.expect_request(route):
        search.fill("任务甲")
    expect(listing.get_by_role("article")).to_have_count(0)
    search.fill("待办乙")
    expect(listing).to_contain_text("任务乙")
    held[0].fulfill(json=bookmark_store.search(owner, query="任务甲"))
    expect(listing).not_to_contain_text("任务甲")

    # 点击另一个窗口退出，再登录其他用户，旧编辑器和在途的旧备注一并失效。
    second = tab.context.new_page()
    second.goto(base)
    expect(second.get_by_title("退出登录")).to_be_visible()
    tab.route("**/chunks/2/bookmark", lambda r: held.append(r), times=1)
    with tab.expect_request("**/chunks/2/bookmark"):
        listing.get_by_title("编辑收藏").click()
    expect(editor.get_by_label("核对收藏")).to_be_visible()
    second.get_by_title("退出登录").click()
    expect(tab.get_by_text("登录知识助手")).to_be_visible()
    register(second, "bookmark_distinct", secrets.token_hex(10))
    expect(tab.get_by_title("我的收藏")).to_have_count(0)
    expect(tab.get_by_title("查看或选择资料")).to_be_visible()
    held[1].fulfill(json=bookmark_store.locate(owner, doc, 2))
    tab.get_by_title("查看或选择资料").click()
    tab.get_by_title("我的收藏").click()
    expect(listing).to_contain_text("还没有收藏")
    expect(editor).to_have_count(0)
    for other_text in ("待办乙", "草稿留在当前页面", "日程.md"):
        expect(tab.locator("body")).not_to_contain_text(other_text)
    second.close()
    assert bookmark_store.locate(owner, doc, 2)["note"] == "待办乙"
    assert sum(embed.calls.values()) == before
    print("PASS bookmark recovery, Unicode limit, stale query, late private note after logout and account change", flush=True)
