"""会话翻页、未发送草稿、资料范围与乱序响应的真实浏览器回归。"""

import secrets

from playwright.sync_api import expect


def verify_history(tab, base, register, capture):
    import db

    tab.goto(base)
    register(tab, "chronology", secrets.token_hex(8))
    owner = db.get_user_by_username("chronology")["id"]
    doc = db.create_document_with_chunks(owner, "轮班规则.md", 8, "legacy", ["值班"], [[1.0]])
    plain = db.create_session(owner)["id"]
    db.add_message(plain, "user", "普通会话", user_id=owner)
    db.add_message(plain, "assistant", "一般答复", user_id=owner)
    sid = db.create_session(owner)["id"]
    for index in range(71):
        user = index % 2 == 0
        db.add_message(sid, "user" if user else "assistant",
                       f"记录第 {index + 1:02} 条" if user else f"回复第 {index + 1:02} 条，保留原文。",
                       user_id=owner, document_scope=[{"id": doc["id"], "filename": doc["filename"]}]
                       if user else [])
    main = tab.locator("main")
    sidebar = tab.locator("aside")
    messages = main.locator("[data-history-message]")
    footer = tab.locator("footer")
    field = tab.get_by_role("textbox", name="消息")
    latest = main.get_by_text("记录第 71 条", exact=True)
    older = tab.get_by_role("button", name="加载更早的消息")
    tab.reload()
    expect(messages).to_have_count(30)
    expect(latest).to_be_in_viewport()
    expect(footer).to_contain_text("仅查 轮班规则.md")
    main.evaluate("(el) => el.scrollTop = 0")
    expect(older).to_be_in_viewport()
    anchor = messages.first.get_attribute("data-history-message")
    before = messages.first.bounding_box()["y"]
    with tab.expect_response(lambda r: "before_id=" in r.url) as response:
        older.click()
    assert response.value.ok
    expect(messages).to_have_count(60)
    after = main.locator(f'[data-history-message="{anchor}"]').bounding_box()["y"]
    assert abs(before - after) <= 3, (before, after)
    main.evaluate("(el) => el.scrollTop = 0")
    older.click()
    expect(messages).to_have_count(71)
    expect(older).to_have_count(0)
    ids = messages.evaluate_all("(nodes) => nodes.map(el => Number(el.dataset.historyMessage))")
    assert ids == sorted(set(ids)) and len(ids) == 71
    tab.get_by_title("回到最新消息").click()
    expect(latest).to_be_in_viewport()
    field.fill("这是一份仅用于轮班规则的草稿")
    recent = sidebar.get_by_role("button", name="记录第 01 条")
    other = sidebar.get_by_role("button", name="普通会话")
    held = []
    pattern = f"**/sessions/{plain}/messages*"
    tab.route(pattern, lambda route: held.append(route))
    other.click()
    expect(field).to_be_disabled()
    expect(tab.get_by_title("发送")).to_be_disabled()
    expect(footer).not_to_contain_text("轮班规则")
    expect(main).to_contain_text("正在加载对话")
    capture(tab, "history-switch")
    recent.click()
    expect(field).to_have_value("这是一份仅用于轮班规则的草稿")
    expect(footer).to_contain_text("仅查 轮班规则.md")
    held.pop().continue_()
    expect(latest).to_be_visible()
    other.click()
    expect(main).to_contain_text("正在加载对话")
    held.pop().abort()
    expect(main.get_by_role("alert")).to_contain_text("加载对话失败")
    expect(field).to_be_disabled()
    tab.unroute(pattern)
    main.get_by_text("重新加载对话").click()
    expect(main).to_contain_text("一般答复")
    expect(field).to_have_value("")
    expect(footer).not_to_contain_text("轮班规则")
    field.fill("普通草稿")
    recent.click()
    expect(field).to_have_value("这是一份仅用于轮班规则的草稿")
    tab.get_by_title("清除资料范围").click()
    other.click()
    expect(field).to_have_value("普通草稿")
    recent.click()
    expect(field).to_be_enabled()
    expect(footer).not_to_contain_text("仅查")
    assert "草稿" not in tab.evaluate("JSON.stringify([localStorage, sessionStorage])")
    tab.reload()
    expect(field).to_have_value("")
    expect(footer).to_contain_text("仅查 轮班规则.md")
    print("PASS 71 messages in 3 pages, stable anchor, stale & failed history, isolated drafts and scope", flush=True)
