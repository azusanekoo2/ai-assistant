"""用真实网页验证对话整理、删除前检查、移动端及搜索请求乱序。"""

import secrets
from playwright.sync_api import expect


def verify_sessions(tab, base, register, capture):
    import db
    import session_store

    tab.goto(base)
    register(tab, "session_settings", secrets.token_hex(10))
    owner = db.get_user_by_username("session_settings")["id"]
    first = db.create_session(owner)["id"]
    db.add_message(first, "user", "旧标题", user_id=owner)
    db.add_message(first, "assistant", "按原始问题得到的回答", user_id=owner)
    second = db.create_session(owner)["id"]
    db.add_message(second, "user", "最近的问题", user_id=owner)
    db.add_message(second, "assistant", "这是一条普通回答", user_id=owner)
    tab.reload()

    field = tab.get_by_role("textbox", name="消息")
    sidebar = tab.locator("aside")
    manager = tab.get_by_role("dialog")
    rows = sidebar.locator("[data-session-id]")
    recent = sidebar.locator(f'[data-session-id="{second}"]')
    pinned = sidebar.locator(f'[data-session-id="{first}"]')
    title = manager.get_by_label("对话标题", exact=True)
    header = tab.locator("header")

    def manage(row):
        row.hover()
        row.get_by_title("管理对话").click()
        expect(title).to_be_visible()

    expect(rows.first).to_have_attribute("data-session-id", second)
    expect(header).to_contain_text("最近的问题")
    field.fill("暂存的草稿")
    manage(pinned)
    expect(title).to_have_value("旧标题")
    expect(manager).to_contain_text("2 条消息")
    title.fill("交班核对")
    manager.get_by_label("置顶对话").check()
    capture(tab, "session-edit")
    manager.get_by_role("button", name="保存").click()
    expect(manager).to_have_count(0)
    expect(rows.first).to_have_attribute("data-session-id", first)
    expect(pinned).to_contain_text("交班核对")
    expect(field).to_have_value("暂存的草稿")
    expect(header).to_contain_text("最近的问题")
    tab.reload()
    expect(rows.first).to_have_attribute("data-session-id", first)
    expect(header).to_contain_text("最近的问题")
    pinned.get_by_text("交班核对").click()
    expect(tab.locator("main")).to_contain_text("按原始问题得到的回答")
    field.fill("编辑标题时仍要保留")
    manage(pinned)
    title.fill("标题已更改")
    title.press("Enter")
    expect(header).to_contain_text("标题已更改")
    expect(field).to_have_value("编辑标题时仍要保留")

    # 先保留一个延迟请求，再换新词。旧结果不能留在可点的列表中，也不能倒灌。
    search = sidebar.get_by_placeholder("搜索对话")
    search.fill("更改")
    expect(pinned).to_be_visible()
    expect(recent).to_have_count(0)
    held = []
    path = "**/api/sessions/page"
    tab.route(path, lambda route: held.append(route), times=1)
    with tab.expect_request(path) as slow:
        search.fill("slow")
    assert slow.value.method == "POST" and slow.value.post_data_json == {"query": "slow", "limit": 40, "cursor": None}
    expect(rows).to_have_count(0)
    expect(sidebar.get_by_text("正在搜索…")).to_be_visible()
    search.fill("最近")
    expect(recent).to_be_visible()
    assert len(held) == 1
    held[0].fulfill(status=200, json={"sessions": [db.get_session(first, owner)]})
    expect(rows.first).to_have_attribute("data-session-id", second)
    expect(pinned).to_have_count(0)

    tab.route(path, lambda route: route.fulfill(status=503), times=1)
    search.fill("retry")
    expect(sidebar.get_by_role("alert")).to_contain_text("获取对话失败")
    expect(rows).to_have_count(0)
    sidebar.get_by_text("重试", exact=True).click()
    expect(sidebar.get_by_text("未找到相关对话")).to_be_visible()
    sidebar.get_by_title("清空搜索").click()
    expect(rows).to_have_count(2)

    # 确认期间有其他页面写入时，旧版删除必须失败。
    manage(pinned)
    manager.get_by_role("button", name="删除对话").click()
    expect(manager).to_contain_text("2 条消息")
    expect(manager).to_contain_text("草稿也会丢失")
    manager.get_by_role("button", name="取消").click()
    expect(title).to_have_value("标题已更改")
    manager.get_by_role("button", name="删除对话").click()
    db.add_message(first, "user", "另一个标签页刚写入的消息", user_id=owner)
    manager.get_by_role("button", name="确认删除").click()
    expect(manager.get_by_role("alert")).to_contain_text("对话已更新")
    expect(manager.get_by_role("button", name="确认删除")).to_be_disabled()
    assert session_store.details(owner, first)["message_count"] == 3
    manager.get_by_text("刷新对话信息").click()
    expect(manager).to_contain_text("3 条消息")
    tab.keyboard.press("Escape")
    expect(manager).to_have_count(0)
    expect(field).to_have_value("编辑标题时仍要保留")

    tab.set_viewport_size({"width": 320, "height": 568})
    tab.get_by_title("展开侧边栏").click()
    manage(pinned)
    manager.get_by_role("button", name="删除对话").click()
    expect(manager).to_contain_text("3 条消息")
    assert manager.evaluate("d => d.scrollWidth <= d.clientWidth")
    capture(tab, "session-delete-mobile")
    manager.get_by_role("button", name="确认删除").click()
    expect(manager).to_have_count(0)
    expect(tab.locator("main")).to_contain_text("这是一条普通回答")
    expect(header).to_contain_text("最近的问题")
    expect(field).to_have_value("")
    assert [row["id"] for row in db.list_sessions(owner)] == [second]
    print("PASS session rename and pin, stale search, retry, draft, conflict on delete, mobile", flush=True)
