"""从检索结果核对原片段。检索不产生对话，加入语义只在点击时触发。"""

import secrets

from playwright.sync_api import expect


def verify_passages(tab, base, register, embed, capture):
    import db
    import rag
    import upload_index

    tab.goto(base)
    register(tab, "passages", secrets.token_hex(8))
    user = db.get_user_by_username("passages")["id"]
    parts = [f"第 {i} 章，一般规定。" for i in range(1, 24)]
    parts[13] = "告警代码 ERR-E407 表示设备温度异常。请联系值班负责人，检查告警设置。"
    parts[20] = "值班表可在工单系统查看。如有设备问题，使用工单通知。"
    _, endpoint, model = rag.get_embedding_config()
    ticket = upload_index.Upload.prepare(user, parts, endpoint, model)
    with db.get_conn() as conn:
        ticket.claim(conn)
    selected = db.create_document_with_chunks(
        user, "设备手册.md", 1000, model, parts, [[1.0, 2.0]] * len(parts), upload=ticket,
    )["id"]
    db.create_document_with_chunks(
        user, "额外资料.md", 400, "legacy", ["ERR-E407 值班 隔壁工区"], [[1.0, 2.0]],
    )
    tab.reload()
    expect(tab.get_by_text("文档资料（2）")).to_be_visible()
    calls = sum(embed.calls.values())
    requests = []
    tab.on("request", lambda r: requests.append(r.post_data_json) if r.url.endswith("/api/documents/retrieve") else None)
    dialog = tab.get_by_role("dialog")
    tab.get_by_title("查看或选择资料").click()
    dialog.get_by_label("选择 设备手册.md").check()
    dialog.get_by_role("button", name="找相关片段").click()
    search = dialog.get_by_label("输入关键词或问题", exact=True)
    area = dialog.get_by_role("region", name="片段检索")
    expect(area.get_by_text("已选 1 份")).to_be_visible()
    search.fill("ERR-E407 值班")
    assert not requests
    search.press("Enter")
    main = area.get_by_role("button", name="打开 设备手册.md 片段 14", exact=True)
    expect(main).to_have_attribute("aria-current", "true")
    expect(area.get_by_text("相关片段 · 2 条")).to_be_visible()
    expect(area).not_to_contain_text("隔壁工区")
    expect(dialog.get_by_text("片段 14", exact=True)).to_be_in_viewport()
    expect(dialog.locator("article").filter(has_text="告警代码").locator("mark").first).to_have_text("ERR")
    assert requests == [{"query": "ERR-E407 值班", "document_ids": [selected], "use_semantic": False}]
    assert sum(embed.calls.values()) == calls
    capture(tab, "passage-search")
    area.get_by_role("button", name="打开 设备手册.md 片段 21", exact=True).click()
    expect(dialog.get_by_text("片段 21", exact=True)).to_be_in_viewport()
    semantic = area.get_by_role("button", name="加入语义检索")
    search.fill("近义提问")
    expect(main).to_have_count(0)
    semantic.click()
    expect(area.get_by_text("已结合语义与关键词查找")).to_be_visible()
    assert embed.calls["近义提问"] == 1 and requests[-1]["use_semantic"]
    expect(area.get_by_text("片段 1 · 语义", exact=True)).to_be_visible()
    # 模型失败后仍能定位关键词命中。改词不自动重发。
    query = "ERR-E407"
    embed.failed.add(query)
    search.fill(query)
    semantic.click()
    expect(area.get_by_text("向量服务暂不可用", exact=False)).to_be_visible()
    expect(main).to_be_visible()
    assert embed.calls[query] == 1
    embed.failed.discard(query)

    # 推迟一次已发出的请求，换范围后迟来的结果不得出现。
    held = []
    tab.route("**/api/documents/retrieve", lambda r: held.append(r), times=1)
    with tab.expect_request("**/api/documents/retrieve"):
        semantic.click()
    expect(area.get_by_text("停止等待")).to_be_visible()
    dialog.get_by_role("button", name="清空", exact=True).click()
    expect(area.get_by_text("全部资料", exact=True)).to_be_visible()
    assert len(held) == 1
    held[0].fulfill(status=200, json={"semantic": "ready", "hits": []})
    expect(area.get_by_role("button", name="关键词查找", exact=True)).to_be_enabled()
    expect(search).to_have_value(query)
    with tab.expect_request("**/api/documents/retrieve") as retried:
        search.press("Enter")
    assert retried.value.post_data_json == {"query": query, "use_semantic": False}
    expect(area.get_by_text("相关片段 · 2 条")).to_be_visible()
    expect(area).to_contain_text("隔壁工区")
    assert "document_ids" not in requests[-1]
    assert sum(embed.calls.values()) == calls + 2
    tab.set_viewport_size({"width": 320, "height": 568})
    expect(main).to_be_in_viewport()
    assert dialog.evaluate("(d) => d.scrollWidth <= d.clientWidth")
    capture(tab, "passage-mobile")
    main.click()
    expect(dialog.get_by_text("片段 14", exact=True)).to_be_in_viewport()
    dialog.get_by_title("返回列表").click()
    expect(main).to_have_attribute("aria-current", "true")
    main.click()
    dialog.get_by_role("button", name="询问片段 14").click()
    expect(tab.locator("footer")).to_contain_text("片段 14 · 设备手册.md")
    assert db.list_sessions(user) == []
    assert sum(embed.calls.values()) == calls + 2
    print("PASS keyword passages, explicit semantic, safe fallback, stale scope, original anchor, mobile", flush=True)
