"""用生产网页核对原文概览、指定片段、恢复和不扩大范围。"""

import secrets
from playwright.sync_api import expect


def verify_focus(tab, base, register, embed, capture):
    import db
    tab.goto(base)
    register(tab, "focus", secrets.token_hex(8))
    owner = db.get_user_by_username("focus")["id"]
    pieces = [f"第{i}节，按班次交接，填写交接登记表。" for i in range(1, 31)]
    first = db.create_document_with_chunks(owner, "交接事项.md", 1800, "legacy", pieces, [[1.0]] * 30)
    second = db.create_document_with_chunks(owner, "补充说明.txt", 40, "legacy", ["交接时间为早上九点。"], [[1.0]])
    tab.reload()
    expect(tab.get_by_text("文档资料（2）")).to_be_visible()
    calls = sum(embed.calls.values())
    requests = []
    tab.on("request", lambda r: requests.append(r.post_data_json) if r.url.endswith("/api/chat") else None)
    dialog = tab.get_by_role("dialog")
    chat = tab.locator("main")
    footer = tab.locator("footer")
    field = tab.get_by_role("textbox", name="消息")
    tab.get_by_title("查看或选择资料").click()
    for doc in [first, second]:
        dialog.get_by_role("checkbox", name="选择 " + doc["filename"]).check()
    dialog.get_by_text("用所选资料提问").click()
    expect(footer).to_contain_text("仅查 2 份资料")
    chat.get_by_text("概括所选资料的要点，注明出处").click()
    expect(footer).to_contain_text("共 31 个片段，抽取 12 段发给模型")
    expect(field).to_have_value("概括所选资料的要点，注明出处")
    assert not requests
    capture(tab, "overview-review")
    tab.get_by_title("发送").click()
    summary = chat.get_by_text("抽取了 12 个片段，未覆盖全文")
    expect(summary).to_be_visible()
    expect(chat).to_contain_text("根据选定原文作答")
    assert len(requests) == 1 and requests[0]["document_focus"] == {"mode": "overview"}
    assert set(requests[0]["document_ids"]) == {first["id"], second["id"]}
    summary.click()
    expect(chat.get_by_text("复制引用", exact=True)).to_have_count(12)
    expect(chat).to_contain_text("交接时间为早上九点。")
    expect(chat).to_contain_text("交接事项.md（片段 30）")
    summary.click()
    tab.reload()
    expect(footer).to_contain_text("概览 · 2 份资料")
    expect(summary).to_be_visible()
    footer.get_by_text("切回检索").click()
    footer.get_by_text("资料概览").click()
    expect(footer).to_contain_text("抽取 12 段")
    tab.set_viewport_size({"width": 320, "height": 568})
    tab.get_by_title("查看或选择资料").click()
    dialog.get_by_title(first["filename"], exact=True).click()
    dialog.get_by_label("在这份文档中查找", exact=True).fill("第19节")
    expect(dialog.get_by_text("匹配 1 个片段")).to_be_visible()
    select = dialog.get_by_role("button", name="询问片段 19")
    expect(select).to_be_in_viewport()
    assert dialog.evaluate("(d) => d.scrollWidth <= d.clientWidth")
    capture(tab, "focus-reader-mobile")
    select.click()
    expect(footer).to_contain_text("片段 19 · 交接事项.md")
    expect(footer).to_contain_text("仅将这一段原文和同范围对话发给模型")
    assert len(requests) == 1
    field.fill("这段要求登记什么？")
    tab.get_by_title("发送").click()
    expect(chat.get_by_text("根据选定原文作答，已读取片段 19。")).to_be_visible()
    expect(tab.get_by_title("发送")).to_be_visible()
    assert requests[-1]["document_focus"] == {"mode": "chunk", "chunk_index": 19}
    assert requests[-1]["document_ids"] == [first["id"]]
    tab.reload()
    expect(footer).to_contain_text("片段 19 · 交接事项.md")
    chat.get_by_text("已提供指定原文片段").click()
    expect(chat.get_by_text("指定原文", exact=True)).to_be_visible()
    expect(chat).to_contain_text(pieces[18])
    expect(chat).not_to_contain_text(pieces[19])
    assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")
    capture(tab, "focus-answer-mobile")
    chat.get_by_text("查看上下文").click()
    expect(dialog.get_by_text("片段 19", exact=True)).to_be_in_viewport()
    tab.keyboard.press("Escape")
    footer.get_by_text("切回检索").click()
    expect(footer).to_contain_text("仅查 交接事项.md")
    expect(footer).not_to_contain_text("片段 19")
    assert sum(embed.calls.values()) == calls
    print("PASS overview review, bounded citations, precise single passage, reload, mobile, no embeddings", flush=True)
