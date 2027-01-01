"""本地草稿、同一导入协议和换号边界。只使用合成文字与临时库。"""

import secrets
from playwright.sync_api import expect

from tests.browser.import_review import CONFIRM, INSPECT, file, open_review, select_files


def button(panel, name):
    return panel.get_by_role("button", name=name, exact=True)


def create(tab, base, register, username):
    import db
    tab.goto(base)
    register(tab, username, secrets.token_hex(8))
    tab.get_by_title("打开资料库").click()
    library = tab.get_by_role("dialog", name="资料库", exact=True)
    button(library, "粘贴文字").click()
    editor = tab.get_by_role("dialog", name="粘贴文字", exact=True)
    review = tab.get_by_role("dialog", name="导入前检查", exact=True)
    return db.get_user_by_username(username)["id"], library, editor, review


def verify_text_draft(tab, base, register, embed, capture):
    import db
    before = sum(embed.calls.values())
    posts = []
    tab.on("request", lambda r: posts.append(r.url) if r.method == "POST" and "/api/documents" in r.url else None)
    uid, library, editor, review = create(tab, base, register, "text_clipboard")
    title, body = editor.get_by_label("资料名称"), editor.get_by_label("正文")
    check = button(editor, "检查文字")
    expect(check).to_be_disabled()
    text = "# 团队交接\n\n- 编号 ZX-4785\n- 配件 12 件 📌\n\n确认后归档。"
    title.fill("相对路径/记录")
    # 使用真实浏览器粘贴路径，编辑器本身不请求读取剪贴板的权限。
    tab.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
    tab.evaluate("(value) => navigator.clipboard.writeText(value)", text)
    body.focus()
    tab.keyboard.press("Control+v")
    expect(body).to_have_value(text)
    expect(check).to_be_disabled()
    expect(editor).to_contain_text("不能包含路径")
    title.fill("交接记录.txt")
    editor.get_by_label("保存格式").select_option("md")
    expect(editor).to_contain_text("交接记录.md")
    expect(editor).to_contain_text(f"{len(text.encode())} 字节")
    assert not tab.evaluate("() => [localStorage, sessionStorage].some(s => JSON.stringify(s).includes('ZX-4785'))")
    capture(tab, "paste-text")
    with tab.expect_download() as pending:
        button(editor, "下载副本").click()
    assert pending.value.suggested_filename == "交接记录.md"
    assert pending.value.path().read_bytes() == text.encode()
    assert not any("/import/" in url for url in posts)
    assert not db.list_documents(uid)
    with tab.expect_response(INSPECT):
        check.click()
    expect(review.get_by_label("仅关键词", exact=True)).to_be_checked()
    expect(review.get_by_role("status")).to_contain_text("已选 1 / 1 份")
    review.locator("summary").click()
    expect(review.get_by_role("article")).to_contain_text("ZX-4785")
    review.get_by_label("语义和关键词", exact=True).check()
    consent = review.get_by_label("同意将所选文件")
    submit = button(review, "确认导入 1 份")
    expect(submit).to_be_disabled()
    consent.check()
    expect(submit).to_be_enabled()
    button(review, "修改文字").click()
    expect(title).to_have_value("交接记录.txt")
    expect(body).to_have_value(text)
    expect(editor.get_by_label("保存格式")).to_have_value("md")
    title.fill("最终记录")
    revised = text.replace("ZX-4785", "ZX-5090")
    body.fill(revised)
    check.click()
    expect(consent).not_to_be_checked()
    expect(submit).to_be_disabled()
    review.locator("summary").click()
    expect(review.get_by_role("article")).to_contain_text("ZX-5090")
    expect(review).not_to_contain_text("ZX-4785")
    assert not db.list_documents(uid)
    review.get_by_label("仅关键词", exact=True).check()
    with tab.expect_response(CONFIRM) as submitted:
        submit.click()
    assert submitted.value.ok
    expect(library.get_by_role("article").first).to_contain_text("ZX-5090")
    assert [doc["filename"] for doc in db.list_documents(uid)] == ["最终记录.md"]
    assert db.get_all_chunks(uid)[0]["content"] == revised
    assert [url.rsplit("/", 1)[1] for url in posts if "/import/" in url] == ["inspect", "inspect", "confirm"]
    other = open_review(tab)
    select_files(tab, other, [file("相同内容.txt", revised)])
    other.get_by_label("仅关键词", exact=True).check()
    expect(other).to_contain_text("已存在「最终记录.md」")
    expect(button(other, "确认导入 0 份")).to_be_disabled()
    button(other, "取消").click()
    button(library, "粘贴文字").click()
    expect(body).to_have_value("")
    expect(title).to_have_value("")
    assert not db.list_sessions(uid) and sum(embed.calls.values()) == before
    print("PASS text paste, local copy, Markdown, edit resets billing, keyword import, reuse from TXT", flush=True)


def verify_text_guards(tab, base, register, embed, capture):
    import db
    import import_review

    before = sum(embed.calls.values())
    uid, library, editor, review = create(tab, base, register, "text_private")
    tab.set_viewport_size({"width": 320, "height": 568})
    title, body = editor.get_by_label("资料名称"), editor.get_by_label("正文")
    text = "草稿只用于校验私有状态，编号 ZX-1112。"
    title.fill("备忘")
    body.fill(text)
    expect(button(editor, "检查文字")).to_be_in_viewport()
    expect(button(editor, "下载副本")).to_be_in_viewport()
    assert editor.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    capture(tab, "paste-text-mobile")
    tab.keyboard.press("Escape")
    discard = tab.get_by_role("dialog", name="放弃这份草稿？")
    expect(discard).to_be_visible()
    tab.keyboard.press("Escape")
    expect(discard).to_have_count(0)
    expect(body).to_have_value(text)
    button(editor, "取消").tap()
    button(discard, "放弃草稿").tap()
    expect(editor).to_have_count(0)
    button(library, "粘贴文字").tap()
    expect(body).to_have_value("")
    title.fill("延时")
    body.fill(text)
    held, requests = [], []
    tab.on("request", lambda r: requests.append(r.url) if "/api/documents/import/" in r.url else None)
    # 拖入文件不应覆盖已输入的草稿，亦不应冒泡到资料库直接上传。
    body.evaluate("""el => {
        const dataTransfer = new DataTransfer()
        dataTransfer.items.add(new File(['不应导入！'], '意外文件.txt'))
        for (const type of ['dragover', 'drop'])
            el.dispatchEvent(new DragEvent(type, { dataTransfer, cancelable: true, bubbles: true }))
    }""")
    expect(body).to_have_value(text)
    assert not requests
    stale = import_review.inspect(uid, "延时.txt", text.encode())
    tab.route(INSPECT, lambda route: held.append(route), times=1)
    with tab.expect_request(INSPECT):
        button(editor, "检查文字").tap()
    button(review, "停止检查").tap()
    expect(body).to_have_value(text)
    held[0].fulfill(json=stale)
    expect(review).to_have_count(0)
    tab.route(INSPECT, lambda route: route.abort("failed"), times=1)
    button(editor, "检查文字").tap()
    expect(review).to_contain_text("网络中断")
    expect(button(review, "确认导入 0 份")).to_be_disabled()
    button(review, "修改文字").tap()
    expect(body).to_have_value(text)
    body.fill("替代旧文字，编号 ZX-1113。")
    button(editor, "检查文字").tap()
    expect(review.get_by_role("status")).to_contain_text("已选 1 / 1")
    review.locator("summary").tap()
    expect(review).to_contain_text("ZX-1113")
    expect(review).not_to_contain_text("ZX-1112")
    assert review.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    capture(tab, "paste-review-mobile")
    button(review, "取消").tap()
    button(discard, "返回草稿").tap()
    expect(review).to_be_visible()
    second = tab.context.new_page()
    second.goto(base)
    expect(second.get_by_title("退出登录")).to_be_visible()
    tab.route(INSPECT, lambda route: held.append(route), times=1)
    with tab.expect_request(INSPECT):
        button(review, "重新检查").tap()
    second.get_by_title("退出登录").click()
    expect(tab.get_by_text("登录知识助手")).to_be_visible()
    register(second, "text_new", secrets.token_hex(8))
    held[1].fulfill(json=stale)
    expect(tab.get_by_title("展开侧边栏")).to_be_visible()
    tab.get_by_title("展开侧边栏").tap()
    tab.get_by_title("打开资料库").tap()
    button(library, "粘贴文字").click()
    expect(title).to_have_value("")
    expect(body).to_have_value("")
    expect(tab.locator("body")).not_to_contain_text("ZX-1112")
    assert not db.list_documents(uid)
    assert not db.list_documents(db.get_user_by_username("text_new")["id"])
    assert len(requests) == 4 and all(url.endswith("/inspect") for url in requests)
    assert sum(embed.calls.values()) == before
    second.close()
    print("PASS mobile draft, discard, dropped file ignored, inspection retry, stop, logout and late response", flush=True)
