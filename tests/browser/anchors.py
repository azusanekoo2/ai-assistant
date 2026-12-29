"""从资料和搜索结果定位同一条很早的原消息，核对草稿、翻页与移动端行为。"""

import secrets
from playwright.sync_api import expect


def verify_anchors(tab, base, register, capture):
    import db
    tab.goto(base)
    register(tab, "anchor", secrets.token_hex(8))
    owner = db.get_user_by_username("anchor")["id"]
    doc = db.create_document_with_chunks(owner, "维修规范.md", 80, "旧模型", ["先断电，再联系当班工程师。"], [[1.0]])
    scope = [{"id": doc["id"], "filename": doc["filename"]}]
    sources = [{"type": "doc", "doc_id": doc["id"], "filename": doc["filename"],
                "chunk_index": 1, "match_mode": "keyword", "content": "先断电，再联系当班工程师。"}]
    for n in range(9):
        sid = db.create_session(owner)["id"]
        db.add_message(sid, "user", f"日常点检第 {n + 1} 组", user_id=owner, document_scope=scope)
    session = db.create_session(owner)["id"]
    ids = []
    for n in range(90):
        question = n % 2 == 0
        text = f"维修记录第 {n + 1} 条"
        if n == 32:
            text = "故障码代表什么？"
        if n == 33:
            text = "设备编号 **ZX-198** 对应的故障需要断电处理。"
        item = db.add_message(
            session, "user" if question else "assistant", text, user_id=owner,
            document_scope=scope if n == 32 else None, sources=sources if n == 33 else None,
        )
        ids.append(item["id"])
    tab.reload()
    main = tab.locator("main")
    sidebar = tab.locator("aside")
    field = tab.get_by_role("textbox", name="消息")
    dialog = tab.get_by_role("dialog", name="资料库")
    located = main.locator('[aria-current="location"]')
    messages = main.locator("[data-history-message]")
    expect(messages).to_have_count(30)
    expect(main).not_to_contain_text("ZX-198")
    field.fill("正在编辑的维修问题")
    tab.get_by_title("查看或选择资料").click()
    dialog.get_by_title("相关会话").click()
    related = dialog.get_by_role("region", name="相关会话")
    expect(related).to_contain_text("10 个会话 · 10 次选用 · 1 条回答引用")
    related.get_by_text("下一页会话").click()
    expect(related).to_contain_text("日常点检第 1 组")
    related.get_by_text("上一页会话").click()
    row = related.get_by_role("button", name="维修记录第 1 条")
    expect(row).to_be_visible()
    capture(tab, "related-conversations")
    with tab.expect_response(lambda r: "around_id=" in r.url) as centered:
        row.click()
    assert centered.value.json()["target_id"] == ids[33]
    expect(located).to_have_attribute("data-history-message", str(ids[33]))
    expect(located).to_be_in_viewport()
    expect(located).to_contain_text("ZX-198")
    expect(messages).to_have_count(30)
    expect(field).to_have_count(0)
    capture(tab, "conversation-target")

    main.get_by_text("加载更早的消息").click()
    expect(messages).to_have_count(48)
    newer = main.get_by_text("加载后续消息")
    with tab.expect_response(lambda r: "after_id=" in r.url) as later:
        newer.click()
    assert later.value.ok
    expect(messages).to_have_count(78)
    newer.click()
    expect(messages).to_have_count(90)
    assert messages.evaluate_all("(rows) => rows.map(row => Number(row.dataset.historyMessage))") == ids
    tab.get_by_role("button", name="定位到原消息").click()
    expect(located).to_be_in_viewport()
    tab.get_by_role("button", name="回到最新对话").click()
    expect(field).to_have_value("正在编辑的维修问题")
    expect(field).to_be_enabled()
    expect(main.get_by_text("维修记录第 90 条", exact=True)).to_be_in_viewport()
    expect(messages).to_have_count(30)
    expect(tab.locator("footer")).not_to_contain_text("维修规范.md")

    search = sidebar.get_by_label("搜索对话")
    search.fill("zx-198")
    match = sidebar.get_by_role("button", name="ZX-198")
    expect(match.locator("mark")).to_have_text("ZX-198")
    match.click()
    expect(located).to_have_attribute("data-history-message", str(ids[33]))
    expect(located).to_be_in_viewport()
    tab.set_viewport_size({"width": 320, "height": 568})
    tab.get_by_role("button", name="定位到原消息").click()
    expect(located).to_be_in_viewport()
    assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")
    capture(tab, "conversation-target-mobile")
    located.get_by_text("参考了 1 处文档片段").click()
    located.get_by_text("查看上下文").click()
    expect(dialog.get_by_text("片段 1", exact=True)).to_be_visible()
    expect(dialog.get_by_text("仅问这份")).to_be_disabled()
    tab.keyboard.press("Escape")
    tab.get_by_role("button", name="回到最新对话").click()
    expect(field).to_be_enabled()
    expect(field).to_have_value("正在编辑的维修问题")
    print("PASS 10 related conversations, 90 messages, exact search and reference location, draft and mobile", flush=True)
