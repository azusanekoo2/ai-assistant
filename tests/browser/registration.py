"""在首个临时账号创建前验证邀请策略及旧注册页，恢复后照常测试开放注册。"""

import os
import secrets
from unittest.mock import patch

from playwright.sync_api import expect


def verify_registration(browser, base, capture):
    code = secrets.token_urlsafe(24)
    password = secrets.token_urlsafe(16)
    owner = browser.new_page(viewport={"width": 375, "height": 760})
    old = browser.new_page()
    requests, errors = [], []
    try:
        with patch.dict(os.environ, REGISTRATION_MODE="single", REGISTRATION_INVITE_CODE=code):
            for page in (owner, old):
                page.set_default_timeout(7500)
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.on("request", lambda req: requests.append(req))
                page.goto(base)
                page.get_by_role("button", name="注册", exact=True).click()
                expect(page.get_by_label("邀请码")).to_have_attribute("type", "password")
                page.locator("#auth-username").fill("owner" if page == owner else "visitor")
                page.locator("#auth-password").fill(password)
                page.locator("#auth-confirm").fill(password)
            submit = owner.get_by_role("button", name="注册并进入")
            submit.click()
            expect(owner.get_by_role("alert")).to_have_text("请输入邀请码")
            assert not any(req.url.endswith("/register") for req in requests)
            owner.get_by_label("邀请码").fill("incorrect")
            submit.click()
            expect(owner.get_by_role("alert")).to_contain_text("邀请码无效")
            owner.get_by_role("button", name="登录", exact=True).click()
            owner.get_by_role("button", name="注册", exact=True).click()
            expect(owner.get_by_label("邀请码")).to_have_value("")
            assert owner.evaluate("document.body.scrollWidth <= innerWidth")
            capture(owner, "registration-mobile")
            owner.locator("#auth-confirm").fill(password)
            owner.get_by_label("邀请码").fill(code)
            submit.click()
            expect(owner.get_by_role("textbox", name="消息")).to_be_visible()
            assert code not in owner.evaluate("JSON.stringify([localStorage,sessionStorage])")

            # 另一个浏览器会话仍停留在首位用户注册之前的页面。
            old.get_by_label("邀请码").fill(code)
            old.get_by_role("button", name="注册并进入").click()
            expect(old.get_by_text("本站已关闭注册", exact=False)).to_be_visible()
            expect(old.get_by_role("button", name="注册", exact=True)).to_have_count(0)
            expect(old.locator("#auth-invite")).to_have_count(0)
            assert not old.evaluate("localStorage.getItem('ai_assistant_token')")
            owner.get_by_role("button", name="展开侧边栏").click()
            owner.get_by_title("退出登录").click()
            expect(owner.get_by_text("本站已关闭注册", exact=False)).to_be_visible()
            owner.locator("#auth-username").fill("owner")
            owner.locator("#auth-password").fill(password)
            owner.get_by_role("button", name="登录", exact=True).click()
            expect(owner.get_by_role("textbox", name="消息")).to_be_visible()
            for req in requests:
                assert code not in req.url
                if not req.url.endswith("/api/auth/register"):
                    assert code not in (req.post_data or "")
            assert not errors, errors
            print("PASS private signup, mobile, closed after first account, stale registration, login", flush=True)
    finally:
        old.close()
        owner.close()
