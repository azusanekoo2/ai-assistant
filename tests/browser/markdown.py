"""拦截全部示例域名请求，核对 Markdown 不自动下载第三方图片。"""

from playwright.sync_api import expect


def verify_images(tab, capture):
    import db

    sent = []

    def fixture(route):
        sent.append(route.request)
        route.fulfill(status=200, content_type="image/svg+xml",
                      body='<svg xmlns="http://www.w3.org/2000/svg" width="80" height="24"></svg>')

    tab.route("https://assets.example.invalid/**", fixture)
    tab.route("**/embedded-image", fixture)
    uid = db.get_user_by_username("focus")["id"]
    session = db.create_session(uid)["id"]
    db.add_message(session, "user", "打开图文说明", user_id=uid)
    db.add_message(session, "assistant", (
        "图文说明\n\n![流程图](https://assets.example.invalid/one.svg)\n\n"
        "[![插图](https://assets.example.invalid/two.svg)](https://example.org/guide)\n\n"
        "![相对地址](/embedded-image) ![无效地址](//assets.example.invalid/other)\n\n"
        "[阅读手册](https://example.org/manual)"
    ), user_id=uid)
    tab.set_viewport_size({"width": 390, "height": 844})
    tab.reload()
    article = tab.locator(".markdown-body").last
    controls = article.get_by_role("button", name="加载外部图片 · assets.example.invalid")
    expect(controls).to_have_count(2)
    expect(article.locator("img")).to_have_count(0)
    expect(article.get_by_role("link", name="阅读手册")).to_have_attribute("rel", "noopener noreferrer")
    expect(article.locator("a button")).to_have_count(0)
    tab.wait_for_load_state("networkidle")
    assert not sent
    capture(tab, "external-image-consent")
    controls.first.click()
    expect(article.get_by_alt_text("流程图")).to_be_visible()
    expect(controls).to_have_count(1)
    assert len(sent) == 1 and sent[0].url == "https://assets.example.invalid/one.svg"
    assert not sent[0].headers.get("referer") and not sent[0].headers.get("authorization")
    tab.reload()
    expect(controls).to_have_count(2)
    expect(article.locator("img")).to_have_count(0)
    tab.wait_for_load_state("networkidle")
    assert len(sent) == 1
    print("PASS markdown images require explicit click, no referrer, no authorization, reset after reload", flush=True)
