"""大量置顶、跨页搜索定位、失败重试和切换搜索词。"""

import secrets

from playwright.sync_api import expect


def verify_session_pages(tab, base, register, capture):
    import db

    tab.goto(base)
    register(tab, "many_sessions", secrets.token_hex(8))
    uid = db.get_user_by_username("many_sessions")["id"]
    with db.get_conn() as conn:
        conn.executemany(
            """INSERT INTO sessions (id,user_id,title,pinned,created_at,updated_at)
               VALUES (?,?,?,?,?,?)""",
            ((f"pages-{i:03}", uid, f"设备档案 {i:03}", int(i < 43), "2026", f"2026-{i // 4:02}")
             for i in range(95)),
        )
        conn.executemany(
            "INSERT INTO messages (session_id,role,content,created_at) VALUES (?,'assistant',?,'2026')",
            ((f"pages-{i:03}", f"点检码 {i:03} 需要核实",) for i in range(95)),
        )
        target = conn.execute("SELECT id FROM messages WHERE session_id='pages-081'").fetchone()[0]

    pages = "**/api/sessions/page"
    with tab.expect_response("**/api/sessions?limit=40") as head:
        tab.reload()
    initial = head.value.json()
    assert len(initial["sessions"]) == 40
    assert initial["latest"]["id"] == "pages-094"
    sidebar = tab.get_by_role("region", name="会话列表")
    search = tab.get_by_label("搜索对话")
    field = tab.get_by_role("textbox", name="消息")
    rows = sidebar.locator("[data-session-id]")
    more = sidebar.get_by_role("button", name="加载更多对话")
    expected = [f"pages-{i:03}" for i in [*range(42, -1, -1), *range(94, 42, -1)]]

    def check(count):
        expect(rows).to_have_count(count)
        ids = rows.evaluate_all("(rows) => rows.map(row => row.dataset.sessionId)")
        assert ids == expected[:count], (ids, expected[:count])

    check(40)
    expect(tab.locator("header")).to_contain_text("设备档案 094")
    expect(tab.locator("main")).to_contain_text("点检码 094")
    field.fill("跨页草稿")
    tab.route(pages, lambda route: route.fulfill(status=503), times=1)
    with tab.expect_request(pages) as failed:
        more.click()
    check(40)
    expect(sidebar.get_by_role("alert")).to_contain_text("获取对话失败")
    with tab.expect_request(pages) as retry:
        sidebar.get_by_text("重试", exact=True).click()
    assert failed.value.post_data_json == retry.value.post_data_json
    assert retry.value.post_data_json == {"limit": 40, "cursor": initial["next_cursor"], "query": ""}
    check(80)
    expect(sidebar.locator('[aria-current="true"]')).to_contain_text("设备档案 094")
    more.press("Enter")
    check(95)
    expect(rows.nth(80).get_by_role("button").first).to_be_focused()
    expect(more).to_have_count(0)
    expect(field).to_have_value("跨页草稿")

    # 换词后即使被取消的下一页响应迟到，也不能出现在新列表中。
    search.fill("点检码")
    check(40)
    held = []
    tab.route(pages, lambda route: held.append(route), times=1)
    with tab.expect_request(pages) as delayed:
        more.click()
    assert delayed.value.post_data_json["query"] == "点检码"
    assert "点检" not in delayed.value.url
    search.fill("点检码 081")
    expect(rows).to_have_count(1)
    held[0].fulfill(json={"sessions": initial["sessions"], "next_cursor": None})
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("设备档案 081")

    search.fill("点检码")
    check(40)
    more.click()
    check(80)
    row = sidebar.locator('[data-session-id="pages-081"]')
    row.get_by_text("设备档案 081").click()
    expect(tab.locator('[aria-current="location"]')).to_have_attribute("data-history-message", str(target))
    expect(field).to_have_count(0)
    capture(tab, "session-pages-result")
    sidebar.locator('[data-session-id="pages-094"]').get_by_text("设备档案 094").click()
    tab.get_by_role("button", name="回到最新对话").click()
    expect(field).to_have_value("跨页草稿")

    tab.get_by_title("清空搜索").click()
    check(40)
    tab.set_viewport_size({"width": 320, "height": 568})
    tab.get_by_title("展开侧边栏").click()
    more.scroll_into_view_if_needed()
    expect(more).to_be_in_viewport()
    assert sidebar.evaluate("e => e.scrollWidth <= e.clientWidth")
    capture(tab, "session-pages-mobile")
    more.click()
    check(80)
    row.get_by_title("管理对话").click()
    dialog = tab.get_by_role("dialog")
    dialog.get_by_label("对话标题", exact=True).fill("核对后改名")
    dialog.get_by_role("button", name="保存").click()
    expect(row).to_contain_text("核对后改名")
    check(80)
    row.get_by_title("管理对话").click()
    dialog.get_by_label("置顶对话").check()
    dialog.get_by_role("button", name="保存").click()
    expect(rows.first).to_have_attribute("data-session-id", "pages-081")
    expect(rows.first).to_be_in_viewport()
    expect(rows).to_have_count(40)
    expect(field).to_have_value("跨页草稿")
    print("PASS 95 sessions, 43 pins, recent outside page, cursor retry, stale append, search anchor, draft, mobile", flush=True)
