"""以 10 页 PDF 检查页码跳转、跨页引用和取消操作，全程只用本地模拟模型。"""

import secrets

from playwright.sync_api import expect

from tests.browser.groups import button
from tests.browser.import_review import file, open_review, select_files
from tests.container.pdf_fixture import pdf


def verify_pdf_pages(tab, base, register, embed, capture):
    tab.goto(base)
    register(tab, "pdfreader", secrets.token_hex(8))
    before = sum(embed.calls.values())
    tab.get_by_title("打开资料库").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    name = "操作手册.PDF"
    raw = pdf("Start One Page J0347", "", "Supply Tasks",
              *[(f"Manual part {i} Equipment maintenance. " * 9) for i in range(4, 11)])
    review = open_review(tab)
    select_files(tab, review, [file(name, raw)])
    expect(review).to_contain_text("PDF · 10 页")
    review.locator("summary").click()
    expect(review).to_contain_text("片段 1 · PDF 第 1、3–4 页")
    expect(review).to_contain_text("片段 7 · PDF 第 9–10 页")
    review.get_by_label("仅关键词", exact=True).check()
    review.get_by_role("button", name="确认导入").click()
    jump = panel.get_by_title("按 PDF 页码定位")
    expect(jump).to_have_text("PDF 共 10 页")
    expect(panel.get_by_role("article").first).to_contain_text("PDF 第 1、3–4 页")
    capture(tab, "pdf-reader")
    panel.get_by_title("相关会话").click()
    expect(jump).to_have_count(0)
    button(panel, "返回原文").click()

    modal = tab.get_by_role("dialog", name="按 PDF 页码定位", exact=True)
    field = modal.get_by_label("PDF 页码", exact=True)
    submit = button(modal, "定位原文")
    jump.click()
    expect(field).to_be_focused()
    field.fill("100")
    expect(field).to_have_value("100")
    expect(submit).to_be_disabled()
    field.fill("2")
    field.press("Enter")
    expect(modal.get_by_role("alert")).to_contain_text("第 2 页没有可提取的文字")
    capture(tab, "pdf-no-text")
    field.fill("10")
    path = "**/api/documents/*/pdf-pages/10"
    tab.route(path, lambda r: r.fulfill(status=503), times=1)
    submit.click()
    expect(modal.get_by_role("alert")).to_contain_text("定位失败")
    pending = []
    tab.route(path, lambda route: pending.append(route), times=1)
    with tab.expect_request(path):
        submit.click()
    button(modal, "取消").click()
    pending[0].continue_()
    expect(modal).to_have_count(0)
    expect(panel.get_by_text("片段 1", exact=True)).to_be_visible()
    contents = panel.get_by_label("在这份文档中查找", exact=True)
    contents.fill("J0347")
    expect(panel.get_by_text("匹配 1 个片段")).to_be_visible()
    jump.click()
    field.fill("10")
    with tab.expect_response(path) as located:
        submit.click()
    assert located.value.json() == {"page": 10, "page_count": 10, "first_chunk": 7, "last_chunk": 7}
    expect(contents).to_have_value("")
    expect(panel.get_by_text("片段 7", exact=True)).to_be_in_viewport()
    expect(panel.get_by_role("article")).to_contain_text("Manual part 10")
    expect(panel.get_by_role("article")).to_contain_text("PDF 第 9–10 页")

    tab.set_viewport_size({"width": 320, "height": 568})
    panel.get_by_title(name, exact=True).filter(has_text="个片段").tap()
    expect(jump).to_be_in_viewport()
    jump.tap()
    field.fill("1")
    expect(submit).to_be_in_viewport()
    capture(tab, "pdf-mobile-jump")
    submit.tap()
    expect(panel.get_by_text("片段 1", exact=True)).to_be_in_viewport()
    expect(panel.get_by_text("PDF 第 1、3–4 页", exact=True)).to_be_visible()
    first = panel.get_by_text("片段 1", exact=True)
    first.evaluate("s => {s.closest('article').parentNode.scrollTop = 560}")
    expect(first).not_to_be_in_viewport()
    jump.tap()
    field.fill("1")
    submit.tap()
    expect(first).to_be_in_viewport()
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth + 1")
    capture(tab, "pdf-mobile-reader")
    button(panel, "选取 操作手册.PDF 片段 1").tap()
    button(panel, "核对选段").tap()
    picked = tab.get_by_role("dialog", name="核对选段", exact=True)
    expect(picked).to_contain_text("选段 1 · 片段 1 · PDF 第 1、3–4 页")
    button(picked, "带回输入框 · 1 段").tap()
    tab.set_viewport_size({"width": 1280, "height": 800})
    tab.get_by_role("textbox", name="消息").fill("交班需要哪些准备？")
    with tab.expect_request("**/api/chat") as chat:
        tab.get_by_title("发送", exact=True).click()
    assert "pdf_pages" not in chat.value.post_data
    main = tab.locator("main")
    expect(main).to_contain_text("已读取片段 1")
    main.get_by_text("已提供 1 个手动选段").click()
    label = "操作手册.PDF（片段 1） · PDF 第 1、3–4 页"
    expect(main).to_contain_text(label)
    tab.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
    main.get_by_text("复制引用", exact=True).click()
    expect(main.get_by_text("已复制", exact=True)).to_be_visible()
    assert tab.evaluate("navigator.clipboard.readText()").startswith(label + "\nStart One")
    capture(tab, "pdf-citations")
    tab.reload()
    main.get_by_text("已提供 1 个手动选段").click()
    expect(main).to_contain_text(label)
    main.get_by_text("查看上下文", exact=True).click()
    expect(panel.get_by_text("片段 1", exact=True)).to_be_in_viewport()
    expect(jump).to_have_text("PDF 共 10 页")
    assert sum(embed.calls.values()) == before
    print("PASS PDF inspection, blank page, cancel and retry, exact jump, 320px, sources, copy and history", flush=True)
