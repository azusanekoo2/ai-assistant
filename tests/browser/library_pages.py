"""资料游标、筛选、跨页选择及账号变更。仅使用本地临时数据库和模拟模型。"""

import re
import secrets

from playwright.sync_api import expect

from tests.browser.groups import button

PAGE = "**/api/documents/page"
RESOLVE = "**/api/documents/resolve"


def title(n):
    return f"现场登记 {n:03}.{('md', 'txt', 'pdf')[n % 3]}"


def key(n, prefix=""):
    return f"{prefix}record-{n:04}"


def seed(tab, base, register, username, prefix=""):
    import bookmark_store
    import db
    import document_groups

    tab.goto(base)
    register(tab, username, secrets.token_hex(10))
    user = db.get_user_by_username(username)["id"]
    with db.get_conn() as conn:
        conn.executemany(
            """INSERT INTO documents(id,user_id,filename,file_size,chunk_count,embedding_model,index_mode,created_at)
               VALUES (?,?,?,512,1,?,?,?)""",
            ((key(i, prefix), user, title(i), "local" if i % 2 else "", "hybrid" if i % 2 else "keyword",
              f"2026-08-01T12:25:01.{i // 4:06}+00:00") for i in range(97)),
        )
        conn.executemany(
            "INSERT INTO doc_chunks(doc_id,chunk_index,content,embedding) VALUES (?,1,?,X'')",
            ((key(i, prefix), f"每日巡检 {(3 if i == 67 else i):03} 核对报表，测量后记录。") for i in range(97)),
        )
    bookmark_store.create(user, key(6, prefix), 1, "仅自己可见的补充")
    bookmark_store.create(user, key(12, prefix), 1, "")
    document_groups.create_group(user, "跨页范围", [key(0, prefix), key(52, prefix)])
    return user


def verify_library_pages(tab, base, register, embed, capture):
    import db

    before = sum(embed.calls.values())
    uid = seed(tab, base, register, "paged_library")
    with tab.expect_response("**/api/documents?limit=40") as initial:
        tab.reload()
    first = initial.value.json()
    assert first["total"] == 97
    assert [d["id"] for d in first["documents"]] == [key(i) for i in range(96, 56, -1)]
    expect(tab.get_by_text("文档资料（97）")).to_be_visible()
    expect(tab.locator("aside").get_by_title("删除文档")).to_have_count(40)
    tab.get_by_text("查看全部 97 份资料").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    rows = panel.get_by_role("checkbox", name=re.compile("^选择 现场登记"))
    next_page = button(panel, "下一页资料")
    previous_page = button(panel, "上一页资料")
    search = panel.get_by_label("搜索文件名或正文", exact=True)
    apply = button(panel, "用所选资料提问")

    def check_page(start, end):
        expect(rows).to_have_count(start - end + 1)
        names = rows.evaluate_all("(nodes) => nodes.map(node => node.getAttribute('aria-label'))")
        assert names == ["选择 " + title(i) for i in range(start, end - 1, -1)]

    def select(i):
        panel.get_by_label("选择 " + title(i), exact=True).check()

    check_page(96, 57)
    select(96)
    tab.route(PAGE, lambda route: route.fulfill(status=503), times=1)
    next_page.click()
    expect(panel.get_by_role("alert")).to_contain_text("查找失败")
    with tab.expect_request(PAGE) as second:
        button(panel, "重试").click()
    assert second.value.post_data_json["cursor"] == first["next_cursor"]
    check_page(56, 17)
    select(46)
    expect(panel.get_by_text("已选 2 / 10")).to_be_visible()
    next_page.click()
    check_page(16, 0)
    expect(next_page).to_be_disabled()
    tab.route(RESOLVE, lambda route: route.fulfill(status=503), times=1)
    select(0)
    expect(panel.get_by_role("alert")).to_contain_text("核对所选资料失败")
    expect(apply).to_be_disabled()
    with tab.expect_request(RESOLVE) as resolve:
        button(panel, "重新核对").click()
    assert resolve.value.post_data_json == {"document_ids": [key(46), key(0)]}
    expect(panel.get_by_text("已选 3 / 10")).to_be_visible()
    expect(apply).to_be_enabled()
    capture(tab, "library-page-3")
    button(panel, "核对已选资料").click()
    review = tab.get_by_role("dialog", name="已选资料", exact=True)
    for index, n in enumerate([96, 46, 0]):
        expect(review.get_by_role("listitem").nth(index)).to_contain_text(title(n))
    capture(tab, "library-selection")
    button(review, "完成").click()
    previous_page.click()
    check_page(56, 17)
    expect(panel.get_by_label("选择 " + title(46), exact=True)).to_be_checked()

    # 翻页时改搜其他词，迟到的无关结果不能覆盖当前选择或阅读器。
    held = []
    tab.route(PAGE, lambda r: held.append(r), times=1)
    with tab.expect_request(PAGE):
        next_page.click()
    with tab.expect_request(PAGE) as search_request:
        search.fill("每日巡检 006")
    assert "006" not in search_request.value.url and search_request.value.post_data_json["query"] == "每日巡检 006"
    expect(rows).to_have_count(1)
    expect(panel.get_by_role("article")).to_contain_text("每日巡检 006")
    held[0].fulfill(status=200, json={"documents": [], "next_cursor": None})
    expect(rows).to_have_count(1)
    expect(panel.get_by_text("已选 3 / 10")).to_be_visible()
    apply.click()
    expect(tab.get_by_text("仅查 3 份资料", exact=True)).to_be_visible()
    tab.get_by_title("查看或选择资料").click()
    button(panel, "资料组").click()
    button(tab.get_by_role("dialog", name="资料组", exact=True), "选用资料组 跨页范围").click()
    expect(panel.get_by_text("已选 2 / 10")).to_be_visible()
    expect(panel.get_by_role("heading", name=title(0))).to_be_visible()
    apply.click()
    expect(tab.get_by_title(title(0) + "、" + title(52), exact=True)).to_be_visible()
    tab.get_by_title("查看或选择资料").click()
    with tab.expect_request("**/api/documents/duplicates?details=true"):
        button(panel, "查找重复").click()
    expect(panel.get_by_text("重复资料 · 1 组")).to_be_visible()
    expect(rows).to_have_count(2)
    expect(panel.get_by_label("选择 " + title(3), exact=True)).to_be_visible()
    button(panel, "返回全部").click()

    # 另一窗口删除一份，必须阻止提问，并允许手动移除失效选择。
    assert db.delete_document(key(52), uid)
    tab.get_by_title("关闭资料库").click()
    tab.get_by_title("刷新文档列表").click()
    expect(tab.get_by_text("文档资料（96）")).to_be_visible()
    expect(tab.get_by_text("所选资料已失效，请重新选择")).to_be_visible()
    tab.get_by_role("textbox", name="消息").fill("保留草稿")
    expect(tab.get_by_title("发送", exact=True)).to_be_disabled()
    tab.get_by_title("查看或选择资料").click()
    button(panel, "移除失效选择").click()
    apply.click()
    expect(tab.get_by_text("仅查 " + title(0))).to_be_visible()
    expect(tab.get_by_role("textbox", name="消息")).to_have_value("保留草稿")
    assert sum(embed.calls.values()) == before
    print("PASS 97 documents, bounded sidebar, 3 pages, retries, stale results, group, duplicates, deleted scope", flush=True)


def verify_library_filters(tab, base, register, embed, capture):
    before = sum(embed.calls.values())
    seed(tab, base, register, "library_filters", "f-")
    tab.reload()
    expect(tab.get_by_text("文档资料（97）")).to_be_visible()
    tab.set_viewport_size({"width": 320, "height": 568})
    tab.get_by_title("查看或选择资料").tap()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    modal = tab.get_by_role("dialog", name="筛选资料", exact=True)
    rows = panel.get_by_role("checkbox", name=re.compile("^选择 现场登记"))
    select = button(panel, "筛选资料")
    expect(rows).to_have_count(40)
    expect(button(panel, "下一页资料")).to_be_in_viewport()
    panel.get_by_label("选择 " + title(96), exact=True).check()
    select.tap()
    for label, value in (("搜索范围", "content"), ("文件类型", "md"), ("索引方式", "keyword"), ("收藏状态", "notes")):
        modal.get_by_label(label).select_option(value)
    expect(button(modal, "应用筛选")).to_be_in_viewport()
    assert modal.evaluate("d => d.scrollWidth <= d.clientWidth")
    capture(tab, "library-mobile-filters")
    with tab.expect_request(PAGE) as request:
        button(modal, "应用筛选").tap()
    body = request.value.post_data_json
    assert (body["search_in"], body["file_type"], body["index_mode"], body["saved"]) == (
        "content", "md", "keyword", "notes")
    expect(rows).to_have_count(1)
    expect(panel.get_by_label("选择 " + title(6), exact=True)).to_be_visible()
    expect(panel).not_to_contain_text("仅自己可见的补充")
    search = panel.get_by_label("搜索正文", exact=True)
    search.fill("仅自己可见的补充")
    expect(panel.get_by_text("未找到相关资料", exact=True)).to_be_visible()
    search.fill("巡检 006")
    expect(rows).to_have_count(1)
    panel.get_by_label("选择 " + title(6), exact=True).check()
    expect(button(panel, "对比资料")).to_be_in_viewport()
    expect(button(panel, "用所选资料提问")).to_be_enabled()
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth && d.scrollHeight <= d.clientHeight + 1")
    capture(tab, "library-mobile-filtered")
    button(panel, "核对已选资料").tap()
    review = tab.get_by_role("dialog", name="已选资料", exact=True)
    expect(review).to_contain_text(title(96))
    expect(review).to_contain_text(title(6))
    expect(button(review, "完成")).to_be_in_viewport()
    capture(tab, "library-mobile-selection")
    button(review, "移除第 1 份已选资料").tap()
    expect(review.get_by_role("listitem")).to_have_count(1)
    review.get_by_text(title(6), exact=True).tap()
    expect(panel.get_by_role("article")).to_contain_text("巡检 006")
    panel.get_by_title("返回列表").tap()
    select.tap()
    modal.get_by_label("搜索范围").select_option("filename")
    button(modal, "应用筛选").tap()
    name = panel.get_by_label("搜索文件名", exact=True)
    name.fill("巡检")
    expect(panel.get_by_text("未找到相关资料", exact=True)).to_be_visible()
    name.fill("现场登记 012")
    expect(rows).to_have_count(1)
    expect(panel.get_by_label("选择 " + title(12), exact=True)).to_be_visible()
    button(panel, "清除筛选").tap()
    expect(panel.get_by_label("搜索文件名或正文", exact=True)).to_have_value("现场登记 012")
    button(panel, "用所选资料提问").tap()
    expect(tab.get_by_text("仅查 " + title(6))).to_be_visible()
    assert sum(embed.calls.values()) == before
    print("PASS 320px touch filters, private note exclusion, cross-page selection, remove one, original reader", flush=True)


def verify_library_scope_guards(tab, base, register, embed, capture):
    import db
    import document_store

    before = sum(embed.calls.values())
    uid = seed(tab, base, register, "history_lookup", "old-")
    other = db.create_session(uid)["id"]
    db.add_message(other, "user", "另一段历史", user_id=uid)
    sid = db.create_session(uid)["id"]
    doc_id = key(0, "old-")
    db.add_message(sid, "user", "指定旧资料", user_id=uid,
                   document_scope=[{"id": doc_id, "filename": "曾用名.md", "focus": {"mode": "overview"}}])
    db.add_message(sid, "assistant", "保留既有对话", user_id=uid)
    old = tab.locator("aside").get_by_role("button", name="指定旧资料")
    ordinary = tab.locator("aside").get_by_role("button", name="另一段历史")
    field = tab.get_by_role("textbox", name="消息")
    send = tab.get_by_title("发送", exact=True)
    footer = tab.locator("footer")
    held = []
    tab.route(RESOLVE, lambda route: held.append(route), times=1)
    with tab.expect_request(RESOLVE) as call:
        tab.reload()
    assert call.value.post_data_json == {"document_ids": [doc_id]}
    expect(footer).to_contain_text("正在核对")
    field.fill("旧资料的草稿")
    expect(send).to_be_disabled()
    ordinary.click()
    expect(field).to_be_enabled()
    expect(field).to_have_value("")
    held.pop().continue_()
    field.fill("另一个草稿")
    expect(send).to_be_enabled()
    expect(footer).not_to_contain_text(title(0))
    tab.route(RESOLVE, lambda r: r.fulfill(status=503), times=1)
    old.click()
    retry = footer.get_by_text("核对失败，点此重试")
    expect(retry).to_be_visible()
    expect(field).to_have_value("旧资料的草稿")
    expect(send).to_be_disabled()
    document_store.rename_document(uid, doc_id, "本周值班记录.md")
    retry.click()
    expect(footer).to_contain_text("概览 · 本周值班记录.md")
    expect(footer).to_contain_text("全部 1 个片段")
    expect(send).to_be_enabled()
    capture(tab, "library-verified-history")

    # 请求已到服务端，登出后再送回原账号名称，不能出现在新身份或新对话中。
    tab.route(RESOLVE, lambda route: held.append(route), times=1)
    with tab.expect_request(RESOLVE):
        tab.get_by_title("刷新文档列表").click()
    expect(send).to_be_disabled()
    payload = held[0].fetch()
    assert "本周值班记录" in payload.text()
    tab.get_by_title("退出登录").click()
    register(tab, "another_library", secrets.token_hex(10))
    held.pop().fulfill(response=payload)
    expect(tab.get_by_text("文档资料（0）")).to_be_visible()
    expect(footer).not_to_contain_text("本周值班记录")
    expect(footer).not_to_contain_text("曾用名")
    expect(field).to_have_value("")
    assert "本周值班记录" not in tab.evaluate("JSON.stringify([localStorage,sessionStorage])")
    assert sum(embed.calls.values()) == before
    print("PASS off-page historical scope, late selection after switching chats and accounts, verification retry", flush=True)


def verify_library_edits(tab, base, register, embed, capture):
    import db
    from tests.browser.import_review import file

    before = sum(embed.calls.values())
    uid = seed(tab, base, register, "paged_edits", "e-")
    tab.reload()
    expect(tab.get_by_text("文档资料（97）")).to_be_visible()
    tab.get_by_title("打开资料库").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    panel.get_by_label("新文件仅按关键词导入", exact=True).check()
    files = panel.locator('input[type="file"]')
    data = "每月校对 12 份文件"
    with tab.expect_response("**/api/documents?limit=40") as refreshed:
        files.set_input_files(file("新入库记录.txt", data))
    assert refreshed.value.json()["total"] == 98
    expect(panel.get_by_text("98 份", exact=True)).to_be_visible()
    expect(panel.get_by_label("选择 新入库记录.txt")).to_be_visible()
    with tab.expect_response("**/api/documents?limit=40") as reused:
        files.set_input_files(file("重复资料.md", data.encode("utf-16")))
    assert reused.value.json()["total"] == 98
    expect(panel.get_by_text("内容已存在", exact=False)).to_be_visible()
    expect(panel.get_by_text("98 份", exact=True)).to_be_visible()

    search = panel.get_by_label("搜索文件名或正文", exact=True)
    search.fill("每日巡检 024")
    expect(panel.get_by_role("heading", name=title(24), exact=True)).to_be_visible()
    panel.get_by_title("重命名文档").click()
    updated = "超出首页的更名.md"
    panel.get_by_label("文件名", exact=True).fill(updated)
    panel.get_by_title("保存文件名").click()
    expect(panel.get_by_role("heading", name=updated, exact=True)).to_be_visible()
    expect(panel.get_by_label("选择 " + updated, exact=True)).to_be_visible()
    panel.get_by_title("删除这份文档").click()
    with tab.expect_response("**/api/documents?limit=40") as removed:
        button(tab, "确认删除").click()
    assert removed.value.json()["total"] == 97
    expect(panel.get_by_text("未找到相关资料", exact=True)).to_be_visible()
    assert len(db.list_documents(uid)) == 97
    search.fill("")
    expect(panel.get_by_label("选择 新入库记录.txt")).to_be_visible()
    expect(panel.get_by_role("checkbox", name=re.compile("^选择 "))).to_have_count(40)
    capture(tab, "library-after-edits")
    assert sum(embed.calls.values()) == before
    print("PASS accurate total after import and alias reuse, off-page rename, delete, and refill", flush=True)
