"""全库问答与原有普通、指定文件模式的切换，以及服务版本变动时的保护。"""

import secrets

from playwright.sync_api import expect

from tests.browser.library_pages import button, key, seed, title


def verify_library_chat(tab, base, register, embed, capture):
    import bookmark_store
    import db
    uid = seed(tab, base, register, "all_docs_chat", "full-")
    oldest = key(0, "full-")
    with db.get_conn() as conn:
        conn.execute("""UPDATE doc_chunks SET content = '全库专用证据 值班 暗号 ZX786'
                        WHERE doc_id IN (SELECT id FROM documents WHERE user_id=? AND id=?)""", (uid, oldest))
    bookmark_store.create(uid, oldest, 1, "本人的备注不能进问答")
    calls = []
    tab.on("request", lambda r: calls.append(r) if r.method == "POST" and "/api/chat" in r.url else None)
    before = sum(embed.calls.values())
    tab.reload()
    tab.get_by_title("查看或选择资料").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    all_docs = button(panel, "仅查全部资料")
    expect(all_docs).to_be_enabled()
    expect(panel.get_by_label("选择 " + title(0), exact=True)).to_have_count(0)
    checkbox = panel.get_by_label("选择 " + title(88), exact=True)
    checkbox.check()
    expect(all_docs).to_have_count(0)
    expect(button(panel, "用所选资料提问")).to_be_enabled()
    checkbox.uncheck()
    panel.get_by_label("搜索文件名或正文", exact=True).fill("巡检 089")
    expect(panel.get_by_label("选择 " + title(89), exact=True)).to_be_visible()
    expect(panel).to_contain_text("含筛选外文件")
    all_docs.click()
    footer = tab.locator("footer")
    field = tab.get_by_role("textbox", name="消息")
    main = tab.locator("main")
    expect(footer).to_contain_text("关闭网页与 MCP")
    expect(footer).to_contain_text("检索词可能发送给向量服务")
    expect(main).not_to_contain_text("用 MCP 计算器")
    expect(footer).not_to_contain_text("资料概览")
    main.get_by_text("搜索资料库中的值班要求，并注明出处").click()
    expect(field).to_have_value("搜索资料库中的值班要求，并注明出处")
    assert not calls
    capture(tab, "library-chat-ready")
    tab.get_by_title("发送").click()
    expect(main).to_contain_text("请核对值班手册")
    expect(main).to_contain_text("仅查全部资料")
    expect(tab.get_by_title("发送")).to_be_visible()
    assert len(calls) == 1
    assert calls[0].url.endswith("/api/chat/library")
    assert set(calls[0].post_data_json) == {"message", "mode", "session_id"}
    session, = db.list_sessions(uid)
    answer = db.get_messages(session["id"], user_id=uid)[-1]
    assert answer["sources"][0]["doc_id"] == oldest
    assert answer["trace"]["library_only"] is True
    assert "本人的备注" not in str(answer)
    tab.reload()
    expect(footer).to_contain_text("仅查全部资料")
    expect(main).to_contain_text("请核对值班手册")
    field.fill("留在全库里的草稿")
    tab.get_by_title("新对话").click()
    expect(footer).not_to_contain_text("仅查全部资料")
    expect(field).to_have_value("")
    field.fill("另一份草稿")
    tab.locator("aside").get_by_role("button", name=session["title"]).click()
    expect(field).to_have_value("留在全库里的草稿")
    expect(field).to_be_enabled()
    expect(footer).to_contain_text("仅查全部资料")
    tab.set_viewport_size({"width": 320, "height": 568})
    expect(footer.get_by_title("清除资料范围")).to_be_in_viewport()
    assert footer.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    capture(tab, "library-chat-mobile")
    footer.get_by_title("查看全部资料").tap()
    expect(all_docs).to_be_in_viewport()
    expect(panel.get_by_label("选择 " + title(88), exact=True)).to_be_visible()
    panel.get_by_label("选择 " + title(88), exact=True).tap()
    button(panel, "用所选资料提问").tap()
    expect(footer).to_contain_text("仅查 " + title(88))
    expect(footer).not_to_contain_text("仅查全部资料")
    footer.get_by_title("清除资料范围").tap()
    expect(footer).not_to_contain_text("仅查")
    tab.get_by_title("发送").tap()
    expect(main.get_by_text("请核对值班手册。", exact=True)).to_have_count(2)
    assert len(calls) == 2 and calls[-1].url.endswith("/api/chat")
    assert sum(embed.calls.values()) == before
    print("PASS library-only chat beyond page one, scope hints, reload, drafts, mobile, selection and normal chat", flush=True)


def verify_library_chat_guards(tab, base, register, embed, capture):
    import db
    import main

    tab.goto(base)
    register(tab, "guard_all_chat", secrets.token_hex(8))
    uid = db.get_user_by_username("guard_all_chat")["id"]
    doc = db.create_document_with_chunks(uid, "一份.txt", 16, "old", ["已保存的值班记录"], [[1.0, 0.0]])
    before = sum(embed.calls.values())
    calls = []
    tab.on("request", lambda r: calls.append(r.url) if r.method == "POST" and "/api/chat" in r.url else None)
    tab.get_by_title("查看或选择资料").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    button(panel, "仅查全部资料").click()
    field = tab.get_by_role("textbox", name="消息")
    footer = tab.locator("footer")
    text = "全库提问不要转发到其他接口"
    field.fill(text)
    tab.route("**/api/chat/library", lambda route: route.fulfill(status=404, json={"detail": "暂不支持"}), times=1)
    tab.get_by_title("发送").click()
    expect(tab.locator("main")).to_contain_text("暂不支持")
    expect(field).to_have_value(text)
    expect(footer).to_contain_text("仅查全部资料")
    assert not db.list_sessions(uid)
    tab.get_by_title("发送").click()
    expect(tab.locator("main")).to_contain_text("请核对值班手册")
    expect(tab.get_by_title("发送")).to_be_visible()

    # 保留历史，但模拟服务版本回退，不允许把原来的全库提问送到普通聊天。
    health = {**main.health_check(), "library_chat": False}
    tab.route("**/api/health", lambda route: route.fulfill(json=health))
    tab.reload()
    expect(footer).to_contain_text("当前服务不支持全库问答")
    field.fill(text)
    expect(tab.get_by_title("发送")).to_be_disabled()
    tab.get_by_title("查看或选择资料").click()
    expect(panel.get_by_label("选择 一份.txt", exact=True)).to_be_visible()
    expect(button(panel, "仅查全部资料")).to_have_count(0)
    panel.get_by_title("关闭资料库").click()
    tab.unroute("**/api/health")
    tab.reload()
    expect(footer).to_contain_text("关闭网页与 MCP")
    field.fill(text)
    # 另一窗口删除最后一份资料。必须通过请求重新检查，不能按普通对话重发。
    assert db.delete_document(doc["id"], uid)
    tab.get_by_title("发送").click()
    expect(footer).to_contain_text("资料库为空")
    expect(field).to_have_value(text)
    expect(tab.get_by_title("发送")).to_be_disabled()
    assert len(calls) == 3 and all(url.endswith("/api/chat/library") for url in calls)
    assert len(db.get_messages(db.list_sessions(uid)[0]["id"], user_id=uid)) == 2
    assert sum(embed.calls.values()) == before
    capture(tab, "library-chat-empty")
    print("PASS library-only retry, obsolete server, empty after deletion, prompt preserved, no external fallback", flush=True)


def verify_library_evidence(tab, base, register, capture):
    """即便模型直接回答或没找到正文，也让用户能辨认依据。"""
    from types import SimpleNamespace as NS
    from unittest.mock import patch
    import db
    import main
    from tests.fake_chat import FakeStream, OfflineChat

    tab.goto(base)
    register(tab, "library_evidence", secrets.token_hex(8))
    uid = db.get_user_by_username("library_evidence")["id"]
    db.create_document_with_chunks(uid, "食谱.txt", 16, "old", ["水果拼盘的做法"], [[1.0, 0.0]])
    tab.get_by_title("查看或选择资料").click()
    button(tab.get_by_role("dialog", name="资料库", exact=True), "仅查全部资料").click()

    field = tab.get_by_role("textbox", name="消息")
    main_view = tab.locator("main")
    send = tab.get_by_title("发送")
    field.fill("上班时间")
    send.click()
    expect(main_view).to_contain_text("本轮检索未返回原文片段")
    provider = OfflineChat()
    immediate = NS(delta=NS(content="不用查也能告诉你。", tool_calls=None), finish_reason="stop")
    with patch.object(main, "get_deepseek_client", return_value=(provider, "offline")), \
            patch.object(provider, "create", return_value=FakeStream([NS(choices=[immediate], usage=None)])):
        field.fill("请直接回答")
        send.click()
        expect(main_view).to_contain_text("本轮未调用资料工具")
        expect(main_view).to_contain_text("不用查也能告诉你")
    tab.reload()
    expect(main_view).to_contain_text("本轮未调用资料工具")
    expect(main_view).to_contain_text("本轮检索未返回原文片段")
    expect(main_view.get_by_text("请核对回答依据", exact=False)).to_have_count(2)
    expect(main_view.locator("pre")).to_be_visible()
    capture(tab, "library-chat-evidence")
    tab.locator("footer").get_by_title("清除资料范围").click()
    field.fill("继续普通对话")
    send.click()
    expect(main_view.get_by_text("请核对值班手册。", exact=True)).to_have_count(2)
    expect(send).to_be_visible()
    expect(main_view.get_by_text("请核对回答依据", exact=False)).to_have_count(2)
    print("PASS whole-library evidence notices for no result, no tool, reload and normal mode", flush=True)
