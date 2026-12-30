"""两个标签页实际编辑资料组，检查变更冲突、重载、移动端与文档删除的影响范围。"""

import secrets

from playwright.sync_api import expect


def button(page, label):
    return page.get_by_role("button", name=label, exact=True)


def verify_groups(browser, base, register, embed, capture):
    import db

    calls = sum(embed.calls.values())
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    context.set_default_timeout(7500)
    errors = []
    context.on("page", lambda page: page.on("pageerror", lambda err: errors.append(str(err))))
    tab = context.new_page()
    try:
        tab.goto(base)
        register(tab, "groups", secrets.token_hex(10))
        uid = db.get_user_by_username("groups")["id"]
        titles = ["运维手册.md", "备班电话.txt", "工作规范与交班流程" * 5 + ".md"]
        ids = []
        for index, title in enumerate(titles):
            result = db.create_document_with_chunks(uid, title, 250, "legacy", [f"值班安排第 {index} 版"], [[1.]])
            ids.append(result["id"])
        tab.reload()
        expect(tab.get_by_text("文档资料（3）")).to_be_visible()
        tab.get_by_title("查看或选择资料").click()
        library = tab.get_by_role("dialog", name="资料库", exact=True)
        modal = tab.get_by_role("dialog", name="资料组", exact=True)
        for title in titles[:2]:
            library.get_by_label("选择 " + title, exact=True).check()
        button(library, "资料组").click()
        button(modal, "保存为新组").click()
        modal.get_by_label("资料组名称").fill("值班资料")
        expect(modal).to_contain_text("当前选择 · 2 份")
        button(modal, "保存").click()
        expect(modal.get_by_role("status")).to_have_text("已保存资料组")
        button(modal, "查看资料组 值班资料").click()
        expect(modal).to_contain_text(titles[0])
        expect(modal).to_contain_text(titles[1])
        expect(button(modal, "用当前选择更新")).to_be_disabled()
        capture(tab, "groups-desktop")

        second = context.new_page()
        second.goto(base)
        second.get_by_title("查看或选择资料").click()
        button(second, "资料组").click()
        button(second, "查看资料组 值班资料").click()
        button(second, "重命名").click()
        second.get_by_label("资料组名称").fill("交接材料")
        button(second, "保存").click()
        expect(button(second, "选用资料组 交接材料")).to_be_enabled()
        button(modal, "选用资料组 值班资料").click()
        expect(modal.get_by_role("alert")).to_contain_text("资料组已变化")
        button(modal, "刷新列表").click()
        button(modal, "选用资料组 交接材料").click()
        expect(library).to_contain_text("已选用「交接材料」")
        second.close()

        # 修改组内资料前查看差异，取消后不变，再次确认后刷新仍可选用。
        library.get_by_label("选择 " + titles[0], exact=True).uncheck()
        library.get_by_label("选择 " + titles[2], exact=True).check()
        button(library, "资料组").click()
        button(modal, "查看资料组 交接材料").click()
        button(modal, "用当前选择更新").click()
        expect(modal).to_contain_text("原来 2 份")
        expect(modal).to_contain_text("当前选择 · 2 份")
        button(modal, "取消").click()
        button(modal, "查看资料组 交接材料").click()
        expect(modal).not_to_contain_text(titles[2])
        button(modal, "用当前选择更新").click()
        button(modal, "确认更新").click()
        expect(modal).to_contain_text("已更新资料组")
        tab.keyboard.press("Escape")
        expect(modal).to_have_count(0)
        expect(library).to_be_visible()

        tab.set_viewport_size({"width": 320, "height": 568})
        tab.reload()
        tab.get_by_title("查看或选择资料").click()
        expect(button(library, "资料组")).to_be_in_viewport()
        assert library.evaluate("d => d.scrollWidth <= d.clientWidth")
        button(library, "资料组").click()
        expect(button(modal, "保存为新组")).to_be_disabled()
        button(modal, "查看资料组 交接材料").click()
        expect(modal).to_contain_text(titles[2])
        assert modal.evaluate("d => d.scrollWidth <= d.clientWidth")
        capture(tab, "groups-mobile")
        button(modal, "选用资料组 交接材料").click()
        expect(library).to_contain_text("已选 2 / 10")
        expect(library.get_by_label("选择 " + titles[0], exact=True)).not_to_be_checked()
        for title in titles[1:]:
            expect(library.get_by_label("选择 " + title, exact=True)).to_be_checked()
        button(library, "找相关片段").click()
        search = library.get_by_label("输入关键词或问题", exact=True)
        search.fill("值班")
        with tab.expect_response("**/api/documents/retrieve") as request:
            search.press("Enter")
        assert request.value.request.post_data_json["document_ids"] == ids[1:]
        expect(library).to_contain_text("相关片段 · 2 条")
        button(library, "返回资料列表").click()
        button(library, "用所选资料提问").click()
        expect(tab.locator("footer")).to_contain_text("仅查 2 份资料")

        tab.get_by_title("查看或选择资料").click()
        library.get_by_title(titles[1], exact=True).click()
        library.get_by_title("删除这份文档").click()
        confirm = tab.get_by_role("dialog", name="删除文档？")
        expect(confirm).to_contain_text("将同时从 1 个资料组中移除")
        button(confirm, "确认删除").click()
        expect(library).to_contain_text("部分所选资料已失效")
        expect(button(library, "用所选资料提问")).to_be_disabled()
        button(library, "移除失效选择").click()
        button(library, "资料组").click()
        expect(modal).to_contain_text("1 份资料")
        button(modal, "查看资料组 交接材料").click()
        expect(modal).not_to_contain_text(titles[1])
        modal.get_by_title("删除资料组").click()
        expect(modal).to_contain_text("原文档、索引和历史对话都会保留")
        button(modal, "确认删除组").click()
        expect(modal).to_contain_text("已删除资料组，原文档保留")
        assert {d["id"] for d in db.list_documents(uid)} == {ids[0], ids[2]}
        assert not db.list_sessions(uid) and sum(embed.calls.values()) == calls
        assert not errors, errors
        print("PASS saved document groups, concurrent update, selected search, deletion warning and mobile", flush=True)
    except Exception:
        for index, page in enumerate(context.pages):
            capture(page, f"failed-group-{index}")
        raise
    finally:
        context.close()
