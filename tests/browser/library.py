"""在真实浏览器中验证资料库与聊天引用的完整往返。"""

import re
from playwright.sync_api import expect


def verify_library(tab, embed, capture):
    tab.bring_to_front()
    title = "员工手册.md"
    renamed = "门店运营手册.md"
    instructions = "晚班交接前核对库存、收银记录和设备状态。\n\n"
    handbook = "\n\n".join([
        "第 %d 章 · 门店流程\n" % i + instructions * 16 for i in range(1, 13)
    ]) + "\n\n值班事件编号 AX-725，先联系当班主管。"
    tab.locator('aside input[type="file"]').set_input_files([
        {"name": name, "mimeType": "text/plain", "buffer": text.encode()}
        for name, text in [
            (title, handbook), (title, "第二份同名资料，包含值班表。"),
            ("工作日历.txt", "本季度活动时间为下午三点。"), ("图片.png", "unsupported"),
        ]
    ])
    expect(tab.get_by_text("文档资料（3）")).to_be_visible()
    expect(tab.get_by_role("alert")).to_contain_text("仅支持")
    tab.get_by_title("关闭提示").click()
    expect(tab.get_by_title(title)).to_have_count(2)
    tab.get_by_title("打开资料库").click()
    dialog = tab.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name="资料库")).to_be_visible()
    search = dialog.get_by_label("搜索文件名或正文", exact=True)
    with tab.expect_request("**/api/documents/search") as lookup:
        search.fill("AX-725")
    assert lookup.value.method == "POST" and lookup.value.post_data_json["query"] == "AX-725"
    expect(dialog.get_by_title(title, exact=True).filter(has_text="AX-725")).to_be_visible()
    expect(dialog.get_by_role("article").filter(has_text="AX-725")).to_be_in_viewport()
    expect(dialog.locator("mark").first).to_have_text("AX-725")
    expect(dialog.get_by_title("下一页")).to_be_disabled()
    expect(dialog.locator("article mark").first).to_be_in_viewport()
    capture(tab, "library-match")
    match = dialog.get_by_role("article").filter(has_text="AX-725")
    selected = int(match.locator("span").first.inner_text().split()[-1])
    match.get_by_role("button", name=f"复制片段 {selected}").click()
    expect(match.get_by_text("已复制")).to_be_visible()
    assert tab.evaluate("navigator.clipboard.readText()") == match.locator("p").inner_text()
    jump = dialog.get_by_text("跳至片段", exact=True)
    jump.click()
    field = dialog.get_by_label("片段编号")
    field.fill("0")
    expect(dialog.get_by_title("前往片段")).to_be_disabled()
    field.press("Escape")
    expect(dialog).to_have_count(1)
    jump.click()
    field.fill("1")
    field.press("Enter")
    expect(dialog.get_by_text("片段 1", exact=True)).to_be_in_viewport()
    jump.click()
    field.fill(str(selected))
    dialog.get_by_title("前往片段").click()
    expect(match).to_be_in_viewport()
    dialog.get_by_title("上一页").click()
    expect(dialog.get_by_title("下一页")).to_be_enabled()
    dialog.get_by_title("下一页").click()
    expect(dialog.get_by_role("article").filter(has_text="AX-725")).to_be_visible()
    inside = dialog.get_by_label("在这份文档中查找", exact=True)
    with tab.expect_request("**/api/documents/*/chunks") as chunks:
        inside.fill("值班事件")
    assert chunks.value.method == "POST" and chunks.value.post_data_json["query"] == "值班事件"
    expect(dialog.get_by_text("匹配 1 个片段")).to_be_visible()
    dialog.get_by_text("查看上下文").click()
    expect(inside).to_have_value("")
    expect(dialog.get_by_role("article").filter(has_text="AX-725")).to_be_in_viewport()
    before = sum(embed.calls.values())
    dialog.get_by_title("重命名文档").click()
    dialog.get_by_label("文件名", exact=True).fill(renamed)
    dialog.get_by_title("保存文件名").click()
    expect(dialog.get_by_role("heading", name=renamed)).to_be_visible()
    expect(dialog.get_by_title(renamed, exact=True).filter(has_text="AX-725")).to_be_visible()
    assert before == sum(embed.calls.values())
    search.fill("")
    dialog.get_by_role("checkbox", name="选择 工作日历.txt").check()
    dialog.get_by_role("checkbox", name="选择 " + renamed).check()
    expect(dialog.get_by_text("已选 2 / 10")).to_be_visible()
    dialog.get_by_title(renamed, exact=True).filter(has_text="个片段").click()
    expect(dialog.get_by_role("article").first).to_be_visible()
    capture(tab, "library-desktop")
    dialog.get_by_text("用所选资料提问").click()
    expect(tab.get_by_text("仅查 2 份资料")).to_be_visible()
    tab.get_by_title("查看或选择资料").click()
    dialog.get_by_title(renamed, exact=True).filter(has_text="个片段").click()
    dialog.get_by_text("仅问这份").click()
    tab.get_by_role("textbox", name="消息").fill("值班事件如何处理？")
    with tab.expect_response(lambda res: res.url.endswith("/api/chat")) as posted:
        tab.get_by_title("发送").click()
    assert len(posted.value.request.post_data_json["document_ids"]) == 1
    expect(tab.get_by_text("复制代码", exact=True)).to_be_visible()
    expect(tab.get_by_text(re.compile("参考了 [0-9]+ 处文档片段"))).to_be_visible()
    tab.get_by_text(re.compile("参考了 [0-9]+ 处文档片段")).click()
    expect(tab.locator("main")).not_to_contain_text("第二份同名资料")
    expect(tab.locator("main")).to_contain_text(renamed)
    capture(tab, "chat-sources")
    tab.get_by_text("复制引用", exact=True).first.click()
    expect(tab.get_by_text("已复制", exact=True).first).to_be_visible()
    assert tab.evaluate("navigator.clipboard.readText()").startswith(renamed + "（片段 ")
    tab.get_by_text("复制代码", exact=True).click()
    expect(tab.get_by_text("已复制", exact=True).last).to_be_visible()
    assert tab.evaluate("navigator.clipboard.readText()") == "print(42)"
    tab.get_by_text("查看上下文").first.click()
    expect(dialog.get_by_role("heading", name=renamed)).to_be_visible()
    expect(dialog.get_by_role("article").first).to_be_visible()
    tab.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    tab.reload()
    expect(tab.locator("footer")).to_contain_text("仅查 " + renamed)
    expect(tab.get_by_text("复制代码", exact=True)).to_be_visible()

    for width, height in [(390, 844), (320, 568), (768, 720)]:
        tab.set_viewport_size({"width": width, "height": height})
        tab.get_by_title("查看或选择资料").click()
        expect(dialog.get_by_label("搜索文件名或正文", exact=True)).to_be_visible()
        if width == 320:
            search.fill("AX-725")
            dialog.get_by_title(renamed, exact=True).filter(has_text="AX-725").click()
            expect(dialog.locator("article mark").first).to_be_in_viewport()
            jump.click()
            field.fill("1")
            expect(dialog.get_by_title("返回列表")).to_be_in_viewport()
            expect(dialog.get_by_title("关闭资料库")).to_be_in_viewport()
            assert dialog.evaluate("(d) => d.scrollTop") == 0
            capture(tab, "jump-mobile")
            field.press("Enter")
            expect(dialog.get_by_text("片段 1", exact=True)).to_be_in_viewport()
            dialog.get_by_title("返回列表").click()
            search.fill("")
        dialog.get_by_role("button", name=re.compile("工作日历.txt")).first.click()
        expect(dialog.get_by_role("article").first).to_be_visible()
        expect(dialog.get_by_text("仅问这份")).to_be_in_viewport()
        assert dialog.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1")
        capture(tab, f"library-{width}")
        if width < 768:
            dialog.get_by_title("返回列表").click()
            expect(dialog.get_by_label("搜索文件名或正文", exact=True)).to_be_visible()
        dialog.get_by_title("关闭资料库").click()
        assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

    tab.set_viewport_size({"width": 1280, "height": 800})
    tab.get_by_title("查看或选择资料").click()
    dialog.get_by_title(renamed, exact=True).filter(has_text="个片段").click()
    dialog.get_by_title("删除这份文档").click()
    tab.get_by_role("button", name="取消", exact=True).click()
    expect(tab.get_by_role("dialog")).to_have_count(1)
    dialog.get_by_title("删除这份文档").click()
    tab.get_by_role("button", name="确认删除").click()
    expect(tab.get_by_role("dialog")).to_have_count(1)
    expect(dialog.get_by_text("2 份", exact=True)).to_be_visible()
    dialog.get_by_title("关闭资料库").click()
    expect(tab.locator("footer")).to_contain_text("所选资料已失效")
    tab.get_by_role("textbox", name="消息").fill("补充问题")
    expect(tab.get_by_title("发送")).to_be_disabled()
    tab.get_by_text(re.compile("参考了 [0-9]+ 处文档片段")).click()
    tab.get_by_text("查看上下文").first.click()
    expect(dialog.get_by_role("alert")).to_contain_text("原文档已删除")
    tab.keyboard.press("Escape")
    tab.get_by_title("清除资料范围").click()
    expect(tab.get_by_title("发送")).to_be_enabled()
    print("PASS batch upload, literal search, anchors, rename, scope, SSE, history, mobile, delete", flush=True)


def verify_keyword(tab, embed, capture):
    import os
    from unittest.mock import patch

    before = sum(embed.calls.values())
    title = "家庭保养记录.md"
    payload = {"name": title, "mimeType": "text/plain", "buffer": "下次更换滤芯 2027 年 6 月".encode()}
    dialog = tab.get_by_role("dialog")
    tab.get_by_title("打开资料库").click()
    checkbox = dialog.get_by_role("checkbox", name="新文件仅按关键词导入")
    checkbox.check()
    expect(dialog.get_by_text("导入时不调用向量服务", exact=False)).to_be_visible()
    with tab.expect_response(lambda res: res.url.endswith("/documents/keyword")) as response:
        dialog.locator('input[type="file"]').set_input_files(payload)
    data = response.value.json()
    assert data["index_mode"] == "keyword" and not data["reused"]
    dialog.get_by_title(title, exact=True).filter(has_text="个片段").click()
    expect(dialog.get_by_role("article").first).to_contain_text("更换滤芯")
    capture(tab, "keyword-import")
    dialog.get_by_title("关闭资料库").click()
    expect(tab.locator("aside").get_by_text("关键词导入", exact=True)).to_be_visible()
    with patch.dict(os.environ, EMBEDDING_API_KEY=""):
        tab.reload()
        expect(tab.locator("aside").get_by_text("关键词导入", exact=True)).to_be_visible()
        with tab.expect_response(lambda res: res.url.endswith("/documents/keyword")) as again:
            tab.locator('aside input[type="file"]').set_input_files(dict(payload, name="改名.txt"))
        assert again.value.json() == dict(data, reused=True)
        expect(tab.get_by_text("内容已存在", exact=False)).to_be_visible()
        tab.get_by_title("打开资料库").click()
        expect(dialog.get_by_text("未配置向量服务，可按关键词导入。")).to_be_visible()
        expect(checkbox).to_have_count(0)
        tab.set_viewport_size({"width": 320, "height": 568})
        dialog.get_by_label("搜索文件名或正文", exact=True).fill("滤芯")
        expect(dialog.get_by_title(title).filter(has_text="滤芯")).to_be_visible()
        expect(dialog.get_by_title("关闭资料库")).to_be_in_viewport()
        assert dialog.evaluate("(d) => d.scrollWidth <= d.clientWidth + 2")
        assert dialog.locator("header").bounding_box()["height"] < 75
        capture(tab, "keyword-mobile")
        tab.keyboard.press("Escape")
        tab.set_viewport_size({"width": 1280, "height": 800})
    assert before == sum(embed.calls.values())
    print("PASS keyword import with and without API key, dedup, mobile, zero embedding calls", flush=True)


def verify_semantic(tab, embed, capture):
    import rag
    tab.reload()
    tab.get_by_title("打开资料库").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    panel.get_by_role("checkbox", name="新文件仅按关键词导入").check()
    name = "值班联系手册.md"
    text = "值班前及时核对名单。\n\n" + ("A" * 15500)
    key = rag.split_text(text)[0]
    before = sum(embed.calls.values())
    with tab.expect_response(lambda res: res.url.endswith("/documents/keyword")) as imported:
        panel.locator('input[type="file"]').set_input_files({
            "name": name, "mimeType": "text/plain", "buffer": text.encode(),
        })
    doc = imported.value.json()
    panel.get_by_title(name).filter(has_text="个片段").click()
    panel.get_by_text("仅问这份").click()
    tab.get_by_role("textbox", name="消息").fill("值班前要做什么？")
    tab.get_by_title("发送").click()
    expect(tab.get_by_text("复制代码", exact=True)).to_have_count(2)
    evidence = tab.get_by_text(re.compile("参考了 [0-9]+ 处文档片段")).last
    evidence.click()
    expect(tab.get_by_text("关键词匹配", exact=True).last).to_be_visible()
    tab.get_by_text("查看上下文").last.click()
    expect(panel.get_by_role("heading", name=name)).to_be_visible()
    panel.get_by_role("button", name="启用语义检索").click()
    confirmation = tab.get_by_role("dialog", name="启用语义检索？")
    expect(confirmation.get_by_text("预计分 2 批", exact=False)).to_be_visible()
    expect(confirmation.get_by_text("可能收费", exact=False)).to_be_visible()
    capture(tab, "semantic-confirm")
    confirmation.get_by_role("button", name="取消").click()
    expect(confirmation).to_have_count(0)
    assert sum(embed.calls.values()) == before
    embed.block(key)
    panel.get_by_role("button", name="启用语义检索").click()
    with tab.expect_response(lambda res: res.url.endswith(f"/{doc['id']}/semantic")) as receipt:
        confirmation.get_by_role("button", name="确认启用").click()
    assert receipt.value.status == 202 and receipt.value.request.post_data_json["confirmed"] is True
    assert embed.started[key].wait(5)
    expect(panel.get_by_text("正在建立语义索引", exact=False).first).to_be_visible()
    tab.reload()
    expect(tab.get_by_role("progressbar")).to_have_attribute("value", "32")
    embed.gates[key].set()
    expect(tab.get_by_role("progressbar")).to_have_count(0, timeout=12_000)
    expect(tab.get_by_role("alert")).to_have_count(0)
    evidence.click()
    with tab.expect_response(lambda res: f"/{doc['id']}/chunks?" in res.url) as refreshed:
        tab.get_by_text("查看上下文").last.click()
    assert refreshed.value.json()["document"]["index_mode"] == "hybrid"
    expect(panel.get_by_text("启用语义检索")).to_have_count(0)
    expect(panel.get_by_role("article").first).to_contain_text("核对名单")
    assert embed.calls[key] == 1
    tab.keyboard.press("Escape")
    print("PASS scoped keyword chat, cancel, confirm, reload upgrade + original citation, one job", flush=True)
