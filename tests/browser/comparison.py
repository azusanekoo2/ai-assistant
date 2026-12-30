"""从复选、翻页、反转、核对原文到并发删除，不写入任何资料或会话。"""

import secrets
from playwright.sync_api import expect


def verify_comparison(tab, base, register, embed, capture):
    import db

    tab.goto(base)
    register(tab, "comparison_reader", secrets.token_hex(10))
    owner = db.get_user_by_username("comparison_reader")["id"]
    before = sum(embed.calls.values())

    def seed(name, chunks):
        return db.create_document_with_chunks(
            owner, name, 1200, "old", chunks, [[1., 0.]] * len(chunks),
        )["id"]

    left = ["设备维护规范", "提交 2 份巡检记录。", "计量单位不变", "夜班只检查一次。",
            "联系当班主管。", "请核对状态。", "标记 🟢 表示正常。"]
    right = ["设备维护规范", "提交 3 份巡检记录。", "计量单位不变", "夜班每两小时检查一次。",
             "联系当班主管。", "指引调整，见公告。", "请核对状态。", "标记 🔴 表示正常。"]
    for n in range(7):
        left.extend([f"相同编号 {n}", f"旧指令 {n}：" + ("L" * 420 if n == 5 else "4 月交接。")])
        right.extend([f"相同编号 {n}", f"新指令 {n}：" + ("M" * 420 if n == 5 else "5 月交接。")])
    first = seed("保养手册.md", left)
    second = seed("保养手册修订.md", right)
    seed("保养手册副本.md", left)
    snapshot = db.get_all_chunks(owner)
    calls = []

    def record(request):
        if request.url.endswith("/documents/compare"):
            assert request.method == "POST"
            calls.append(request.post_data_json)

    tab.on("request", record)
    tab.reload()
    tab.get_by_title("查看或选择资料").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    comparison = tab.get_by_role("dialog", name="对比资料", exact=True)
    entry = panel.get_by_role("button", name="对比资料", exact=True)
    first_box = panel.get_by_role("checkbox", name="选择 保养手册.md", exact=True)
    second_box = panel.get_by_role("checkbox", name="选择 保养手册修订.md", exact=True)
    third_box = panel.get_by_role("checkbox", name="选择 保养手册副本.md", exact=True)
    first_box.check()
    expect(entry).to_have_count(0)
    second_box.check()
    third_box.check()
    expect(entry).to_have_count(0)
    third_box.uncheck()
    entry.click()
    rows = comparison.get_by_role("article")
    expect(rows).to_have_count(6)
    assert len(calls) == 1 and calls[0]["document_ids"] == [first, second]
    expect(comparison).to_contain_text("变化 10")
    expect(comparison).to_contain_text("新增 1")
    expect(rows.first.locator("mark")).to_have_text(["2", "3"])
    capture(tab, "comparison")
    comparison.get_by_title("互换基准与对照").click()
    expect(rows.first.locator("mark")).to_have_text(["3", "2"])
    expect(comparison).to_contain_text("移除 1")
    assert len(calls) == 1
    comparison.get_by_title("下一页对比").click()
    expect(comparison).to_contain_text("7–11 / 11")
    assert calls[-1]["offset"] == 6
    expect(comparison.get_by_title("下一页对比")).to_be_disabled()
    toggle = comparison.get_by_label("显示全部片段")
    toggle.press("Space")
    expect(comparison).to_contain_text("1–6 / 22")
    expect(toggle).to_be_checked()
    expect(toggle).to_be_focused()
    assert calls[-1]["include_equal"] and calls[-1]["offset"] == 0
    expect(rows.first).to_contain_text("设备维护规范")
    toggle.uncheck()
    expect(comparison).to_contain_text("1–6 / 11")
    inspect = rows.first.get_by_role("button", name="查看基准原文片段 2")
    inspect.click()
    context = tab.get_by_role("dialog", name="基准原文", exact=True)
    expect(context).to_contain_text("提交 3 份巡检记录。")
    expect(context.get_by_title("删除这份文档")).to_have_count(0)
    expect(context.get_by_title("重命名文档")).to_have_count(0)
    expect(context.get_by_text("重建语义索引")).to_have_count(0)
    expect(context.get_by_text("问这段")).to_have_count(0)
    context.get_by_title("返回对比").click()
    expect(context).to_have_count(0)
    expect(inspect).to_be_visible()
    tab.set_viewport_size({"width": 320, "height": 568})
    expect(rows.first.locator("mark")).to_have_text(["3", "2"])
    assert comparison.locator("time").evaluate_all(
        "dates => dates.length === 2 && dates.every(t => t.scrollWidth <= t.clientWidth)"
    )
    capture(tab, "comparison-mobile")
    comparison.get_by_title("下一页对比").tap()
    expect(comparison).to_contain_text("7–11 / 11")
    assert comparison.evaluate(
        "d => [d,...d.querySelectorAll('header, section, article, footer')].every(x => x.scrollWidth <= x.clientWidth)"
    )
    tab.keyboard.press("Escape")
    expect(comparison).to_have_count(0)
    expect(first_box).to_be_checked()
    expect(second_box).to_be_checked()
    second_box.uncheck()
    third_box.check()
    tab.route("**/api/documents/compare", lambda r: r.fulfill(status=503), times=1)
    entry.click()
    expect(comparison.get_by_role("alert")).to_be_visible()
    comparison.get_by_text("重试", exact=True).click()
    expect(comparison).to_contain_text("原文片段和顺序相同")
    assert db.get_all_chunks(owner) == snapshot
    assert db.list_sessions(owner) == []
    assert sum(embed.calls.values()) == before
    # 在另一个页面删掉正在比较的文件，重新请求后不继续展示上次的正文。
    db.delete_document(first, owner)
    toggle.tap()
    expect(comparison.get_by_role("alert")).to_contain_text("已删除或不可用")
    expect(rows).to_have_count(0)
    expect(toggle).to_be_checked()
    expect(toggle).to_be_disabled()
    expect(comparison.get_by_text("保养手册.md", exact=True)).to_have_count(0)
    comparison.get_by_text("返回并刷新资料").click()
    expect(comparison).to_have_count(0)
    expect(panel).to_contain_text("部分所选资料已失效")
    expect(entry).to_have_count(0)
    expect(panel.get_by_text("用所选资料提问")).to_be_disabled()
    print("PASS comparison, direction, page, highlights, read-only original, stale selection, mobile", flush=True)
