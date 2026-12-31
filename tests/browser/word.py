"""Word 导入前检查、同批复用、浏览器摘要和按 DOCX 筛选。只用临时数据库。"""

import secrets
from zipfile import ZIP_STORED

from playwright.sync_api import expect

from tests.browser.groups import button
from tests.browser.import_review import file, open_review, select_files
from tests.container.word_fixture import docx, paragraph, table


def verify_word(tab, base, register, embed, capture):
    import db

    tab.goto(base)
    register(tab, "word_reader", secrets.token_hex(10))
    owner = db.get_user_by_username("word_reader")["id"]
    before = sum(embed.calls.values())
    name = "班组交接.DOCX"
    body = paragraph("下班前核对。") + table([["设备", "编号"], ["压力计", "EQ-2784"]])
    raw = docx(body, compression=ZIP_STORED, extra={
        "word/media/unused.png": b"x" * 280000, "word/header1.xml": paragraph("只在页眉的内容"),
    })
    plain = "下班前核对。\n\n设备 | 编号\n\n压力计 | EQ-2784"
    requests = []
    tab.on("request", lambda r: requests.append(r) if r.method == "POST" and "/api/documents" in r.url else None)
    tab.get_by_title("打开资料库").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    picker = panel.locator('input[type="file"]').first
    assert ".docx" in picker.get_attribute("accept")
    review = open_review(tab)
    assert ".docx" in review.locator('input[type="file"]').get_attribute("accept")
    select_files(tab, review, [
        file(name, raw), file("同内容.md", plain), file("不支持.doc", b"old"), file("损坏.docx", b"bad"),
    ])
    expect(review).to_contain_text("与第 1 份内容相同")
    expect(review).to_contain_text("另存为普通 .docx")
    expect(review).to_contain_text("无法读取 DOCX")
    assert len([r for r in requests if r.url.endswith("/inspect")]) == 3
    first = review.get_by_role("article").first
    expect(first).to_contain_text("DOCX")
    first.locator("summary").click()
    expect(first).to_contain_text("压力计 | EQ-2784")
    expect(first).not_to_contain_text("只在页眉的内容")
    expect(first).to_contain_text("跳过页眉")
    review.get_by_label("仅关键词", exact=True).check()
    expect(first.get_by_role("checkbox")).to_be_checked()
    capture(tab, "word-review")
    button(review, "确认导入 1 份").click()
    expect(panel.get_by_role("article").first).to_contain_text("压力计 | EQ-2784")
    expect(panel.get_by_title("按 PDF 页码定位")).to_have_count(0)
    expect(panel).not_to_contain_text("只在页眉的内容")
    assert len(db.list_documents(owner)) == 1
    panel.get_by_label("新文件仅按关键词导入").check()
    with tab.expect_response("**/api/documents/keyword/preflight") as result:
        picker.set_input_files(file("另一个文件名.docx", raw))
    assert result.value.json()["status"] == "completed"
    assert result.value.request.post_data_json["kind"] == "docx"
    expect(tab.get_by_text("内容已存在", exact=False).first).to_be_visible()
    assert not any(r.url.endswith("/keyword") for r in requests)
    with tab.expect_response("**/api/documents/keyword"):
        picker.set_input_files(file("其他资料.md", "另有编号 EQ-2784"))
    expect(panel.get_by_label("选择 其他资料.md", exact=True)).to_be_visible()
    panel.get_by_title("筛选资料").click()
    chooser = tab.get_by_role("dialog", name="筛选资料", exact=True)
    chooser.get_by_label("文件类型").select_option("docx")
    chooser.get_by_label("搜索范围").select_option("content")
    button(chooser, "应用筛选").click()
    panel.get_by_label("搜索正文", exact=True).fill("EQ-2784")
    row = panel.get_by_title(name, exact=True).filter(has_text="EQ-2784")
    expect(row).to_be_visible()
    expect(panel.get_by_label("选择 其他资料.md", exact=True)).to_have_count(0)
    assert any(r.url.endswith("/page") and r.post_data_json.get("file_type") == "docx" for r in requests)
    row.click()
    expect(panel.get_by_role("article").first).to_contain_text("压力计 | EQ-2784")
    capture(tab, "word-filter")
    tab.set_viewport_size({"width": 320, "height": 568})
    panel.get_by_title("返回列表").tap()
    row.tap()
    expect(panel.get_by_role("article").first).to_be_in_viewport()
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth + 1")
    capture(tab, "word-mobile")
    assert len(db.list_documents(owner)) == 2 and not db.list_sessions(owner)
    assert sum(embed.calls.values()) == before
    print("PASS DOCX review, table row, legacy rejection, text reuse, preflight, type filter and narrow reader", flush=True)
