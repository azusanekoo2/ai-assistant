"""跨资料库入口选段，在真实浏览器核对发送范围、笔记隔离、断线及失效恢复。"""

import secrets

from playwright.sync_api import expect


def choose(container, name, number):
    toggle = container.get_by_role("button", name=f"选取 {name} 片段 {number}", exact=True)
    toggle.click()
    expect(toggle).to_have_attribute("aria-pressed", "true")


def verify_selected_passages(tab, base, register, embed, capture):
    import bookmark_store
    import db

    tab.goto(base)
    register(tab, "pick_passages", secrets.token_hex(10))
    owner = db.get_user_by_username("pick_passages")["id"]
    content = [f"交接单第 {i} 条，按时检查电源。" for i in range(1, 16)]
    first = db.create_document_with_chunks(owner, "工作制度.md", 180, "legacy", content, [[1.0]] * 15)["id"]
    second = db.create_document_with_chunks(
        owner, "现场记录.txt", 120, "legacy", ["普通台账", "编号 QX901 的电源需在早班前检查。"], [[1.0]] * 2,
    )["id"]
    secret = "仅供自己检查的批注"
    for pos in range(1, 11):
        bookmark_store.create(owner, first, pos, secret)
    stored = db.get_all_chunks(owner)
    before = sum(embed.calls.values())
    path = "**/api/documents/passages/preview"
    calls = []
    previews = []

    def record(request):
        if request.url.endswith("/api/chat"):
            calls.append(request.post_data_json)
        if request.url.endswith("/api/documents/passages/preview"):
            previews.append(request.post_data_json)

    tab.on("request", record)
    tab.reload()
    field = tab.get_by_role("textbox", name="消息")
    field.fill("交接和现场记录有哪些共同要求？")
    library = tab.get_by_role("dialog", name="资料库", exact=True)
    listing = tab.get_by_role("dialog", name="我的收藏", exact=True)
    review = tab.get_by_role("dialog", name="核对选段", exact=True)
    apply = review.get_by_role("button", name="带回输入框")
    tab.get_by_title("查看或选择资料").click()
    library.get_by_title("我的收藏").click()
    expect(listing).to_contain_text("1–8 / 10 条")
    choose(listing, "工作制度.md", 10)
    listing.get_by_title("下一页收藏").click()
    choose(listing, "工作制度.md", 2)
    expect(listing).to_contain_text("2 / 12 段")
    listing.get_by_role("button", name="核对选段").click()
    expect(apply).to_be_enabled()
    expect(review).not_to_contain_text(secret)
    expect(review.locator("article")).to_have_count(2)
    expect(review.locator("article").first).to_contain_text(content[1])
    review.get_by_role("button", name="继续选段").click()
    listing.get_by_title("关闭收藏").click()
    library.get_by_title("工作制度.md", exact=True).click()
    choose(library, "工作制度.md", 4)
    library.get_by_role("button", name="找相关片段").click()
    search = library.get_by_label("输入关键词或问题", exact=True)
    search.fill("QX901")
    search.press("Enter")
    choose(library.get_by_role("region", name="片段检索"), "现场记录.txt", 2)
    expect(library).to_contain_text("4 / 12 段 · 2 份资料")
    capture(tab, "passage-picker")
    tab.route(path, lambda route: route.fulfill(status=503), times=1)
    library.get_by_role("button", name="核对选段").click()
    expect(review.get_by_role("alert")).to_contain_text("未能核对全部选段")
    expect(apply).to_be_disabled()
    review.get_by_text("重新核对", exact=True).click()
    expect(apply).to_be_enabled()
    expect(review.locator("article")).to_have_count(4)
    review.get_by_role("button", name="移出 工作制度.md 片段 4").click()
    expect(review.locator("article")).to_have_count(3)
    expect(review).not_to_contain_text(secret)
    expect(review).not_to_contain_text(content[3])
    expect(review).to_contain_text(content[9])
    expect(review).to_contain_text("编号 QX901")
    expected = {"document_ids": [first, second], "document_focus": {"mode": "passages", "passages": [
        {"doc_id": first, "chunk_index": 2}, {"doc_id": first, "chunk_index": 10},
        {"doc_id": second, "chunk_index": 2},
    ]}}
    assert previews[-1] == expected and secret not in str(previews)
    assert not calls and not db.list_sessions(owner)
    capture(tab, "passage-review")
    apply.click()
    expect(library).to_have_count(0)
    expect(field).to_have_value("交接和现场记录有哪些共同要求？")
    expect(tab.locator("footer")).to_contain_text("已选 3 段 · 2 份资料")
    assert not calls
    tab.get_by_title("发送").click()
    main = tab.locator("main")
    expect(main).to_contain_text("已读取片段 2、10、2")
    expect(tab.get_by_title("发送")).to_be_visible()
    assert len(calls) == 1 and secret not in str(calls) and content[1] not in str(calls)
    for key, value in expected.items():
        assert calls[0][key] == value
    sources = main.get_by_text("已提供 3 个手动选段")
    sources.click()
    expect(main).to_contain_text("选段 3 · 现场记录.txt（片段 2）")
    expect(main).not_to_contain_text(secret)
    expect(main).not_to_contain_text("相关度")
    expect(main.get_by_text("复制引用", exact=True)).to_have_count(3)
    assert db.get_all_chunks(owner) == stored
    tab.reload()
    expect(tab.locator("footer")).to_contain_text("已选 3 段 · 2 份资料")
    tab.set_viewport_size({"width": 320, "height": 568})
    field.fill("确认后再发送")
    tab.get_by_title("核对当前选段").tap()
    expect(apply).to_be_enabled()
    expect(review.locator("article")).to_have_count(3)
    assert review.evaluate("d => [d,...d.querySelectorAll('header,section,article,footer')].every(n => n.scrollWidth <= n.clientWidth)")
    capture(tab, "passage-review-mobile")
    apply.tap()
    expect(field).to_have_value("确认后再发送")
    assert db.delete_document(second, owner)
    tab.get_by_title("发送").tap()
    expect(tab.locator("footer")).to_contain_text("所选资料已失效")
    expect(field).to_have_value("确认后再发送")
    expect(tab.get_by_title("发送")).to_be_disabled()
    sid = db.list_sessions(owner)[0]["id"]
    assert len(db.get_messages(sid, user_id=owner)) == 2
    tab.get_by_title("核对当前选段").tap()
    expect(review.get_by_role("alert")).to_contain_text("所选资料或片段已失效")
    expect(apply).to_be_disabled()
    expect(review).not_to_contain_text(content[1])
    review.get_by_role("button", name="移出 现场记录.txt 片段 2").tap()
    expect(apply).to_be_enabled()
    apply.tap()
    expect(tab.get_by_title("发送")).to_be_enabled()
    expect(tab.locator("footer")).to_contain_text("已选 2 段 · 工作制度.md")
    expect(field).to_have_value("确认后再发送")
    assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")
    capture(tab, "passage-draft-mobile")
    tab.locator("footer").get_by_text("切回检索").tap()
    expect(tab.locator("footer")).to_contain_text("仅查 工作制度.md")
    assert len(calls) == 2 and sum(embed.calls.values()) == before
    assert bookmark_store.search(owner)["total"] == 10
    print("PASS picked passages across bookmarks, reader and search, preview retry, no notes, citations, deletion, mobile", flush=True)


def verify_selected_guards(tab, base, register, embed, capture):
    import bookmark_store
    import db
    import document_focus

    tab.goto(base)
    register(tab, "pick_guards", secrets.token_hex(10))
    uid = db.get_user_by_username("pick_guards")["id"]
    private = "仅本账号可见"
    name = "校验记录.md"
    doc = db.create_document_with_chunks(
        uid, name, 123, "old", [f"{private} · {i}" for i in range(1, 14)], [[1.0]] * 13,
    )["id"]
    for n in range(1, 14):
        bookmark_store.create(uid, doc, n)
    before = sum(embed.calls.values())
    tab.reload()
    tab.get_by_title("查看或选择资料").click()
    tab.get_by_title("我的收藏").click()
    listing = tab.get_by_role("dialog", name="我的收藏", exact=True)
    review = tab.get_by_role("dialog", name="核对选段", exact=True)
    preview = listing.get_by_role("button", name="核对选段")
    apply = review.get_by_role("button", name="带回输入框")
    for i in range(13, 1, -1):
        if i == 5:
            listing.get_by_title("下一页收藏").click()
        choose(listing, name, i)
    expect(listing).to_contain_text("12 / 12 段")
    expect(listing.get_by_role("button", name=f"选取 {name} 片段 1", exact=True)).to_be_disabled()
    path = "**/api/documents/passages/preview"
    held = []

    def delay():
        tab.route(path, lambda route: held.append(route), times=1)
        with tab.expect_request(path) as pending:
            preview.click()
        expect(review.get_by_label("正在核对选段")).to_be_visible()
        expect(apply).to_be_disabled()
        query = pending.value.post_data_json
        focus = document_focus.Passages(**query["document_focus"])
        scope, sources = document_focus.read(uid, query["document_ids"], focus)
        return {"document_scope": scope, "sources": sources}

    stale = delay()
    tab.keyboard.press("Escape")
    expect(review).to_have_count(0)
    listing.get_by_role("button", name=f"选取 {name} 片段 2", exact=True).click()
    choose(listing, name, 1)
    preview.click()
    expect(apply).to_be_enabled()
    expect(review.locator("article")).to_have_count(12)
    held[0].fulfill(json=stale)
    expect(review.locator("article").first).to_contain_text(f"{private} · 1")
    expect(review.locator("article").nth(1)).to_contain_text(f"{private} · 3")
    capture(tab, "selected-limit")
    review.get_by_text("继续选段").click()
    listing.get_by_text("清空选段").click()
    expect(preview).to_have_count(0)
    choose(listing, name, 1)

    # 弹窗打开时另一页切换账号。离开后才到达的旧内容不得进入新用户的输入框或资料库。
    second = tab.context.new_page()
    second.goto(base)
    expect(second.get_by_title("退出登录")).to_be_visible()
    late = delay()
    second.get_by_title("退出登录").click()
    expect(tab.get_by_text("登录知识助手")).to_be_visible()
    register(second, "picked_another_user", secrets.token_hex(10))
    expect(tab.get_by_title("查看或选择资料")).to_be_visible()
    held[1].fulfill(json=late)
    expect(tab.get_by_role("dialog")).to_have_count(0)
    expect(tab.locator("body")).not_to_contain_text(private)
    expect(tab.locator("body")).not_to_contain_text(name)
    expect(tab.get_by_role("textbox", name="消息")).to_have_value("")
    tab.get_by_title("查看或选择资料").click()
    expect(tab.get_by_text("核对选段")).to_have_count(0)
    expect(tab.locator("body")).not_to_contain_text(private)
    second.close()
    assert not db.list_sessions(uid)
    assert sum(embed.calls.values()) == before
    print("PASS exact selection limit, replacement while preview pending, cross-tab logout, no late private excerpts", flush=True)
