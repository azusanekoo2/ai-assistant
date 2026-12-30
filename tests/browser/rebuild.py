"""模拟同名模型更换向量空间，验证原文仍可读且替换必须单独确认。"""

import os
import secrets
from unittest.mock import patch

from playwright.sync_api import expect


def verify_rebuild(tab, base, register, embed, capture):
    import db

    tab.goto(base)
    register(tab, "rebuild_reader", secrets.token_hex(10))
    owner = db.get_user_by_username("rebuild_reader")["id"]
    title = "设备保养指引.md"
    body = "夏季每周检查一次过滤器，记录压差并通知当班人员。"
    file = {"name": title, "mimeType": "text/plain", "buffer": body.encode()}
    with tab.expect_response(lambda res: res.url.endswith("/documents") and res.request.method == "POST") as uploaded:
        tab.locator('aside input[type="file"]').set_input_files(file)
    doc = uploaded.value.json()
    expect(tab.get_by_text("文档资料（1）")).to_be_visible()
    assert embed.calls[body] == 1
    before = db.get_all_chunks(owner)
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    start = panel.get_by_role("button", name="重建语义索引", exact=True)
    confirmation = tab.get_by_role("dialog", name="重建语义索引？")
    replace = confirmation.get_by_role("button", name="确认替换")

    with patch.dict(os.environ, EMBEDDING_REVISION="reader-test-v2"):
        tab.get_by_title("查看或选择资料").click()
        panel.get_by_title(title).filter(has_text="个片段").click()
        expect(panel.get_by_role("article").first).to_contain_text(body)
        expect(panel).to_contain_text("当前使用关键词检索")
        expect(panel.get_by_role("button", name="启用语义检索")).to_have_count(0)
        start.click()
        expect(confirmation).to_contain_text("模型同名")
        expect(confirmation).to_contain_text("可能收费")
        expect(confirmation).to_contain_text("无法直接撤销")
        capture(tab, "rebuild-confirm")
        confirmation.get_by_role("button", name="取消").click()
        assert embed.calls[body] == 1
        # 确认后配置再次变化，必须重新核对，不能悄悄按第三种配置扣费。
        start.click()
        with patch.dict(os.environ, EMBEDDING_REVISION="reader-test-v3"):
            with tab.expect_response("**/api/documents/*/semantic") as changed:
                replace.click()
            assert changed.value.status == 409
            expect(panel.get_by_text("重新核对", exact=True)).to_be_visible()
        assert embed.calls[body] == 1 and db.get_all_chunks(owner) == before
        panel.get_by_text("重新核对", exact=True).click()
        start.click()
        tab.set_viewport_size({"width": 320, "height": 568})
        assert confirmation.evaluate("d => d.scrollWidth <= d.clientWidth")
        capture(tab, "rebuild-confirm-mobile")
        with tab.expect_response("**/api/documents/*/semantic") as rebuilt:
            replace.click()
        assert rebuilt.value.request.post_data_json["replace_existing"] is True
        assert rebuilt.value.status == 200 and rebuilt.value.json()["id"] == doc["id"]
        expect(start).to_have_count(0)
        expect(panel).not_to_contain_text("当前使用关键词检索")
        expect(panel.get_by_role("article").first).to_contain_text(body)
        assert embed.calls[body] == 2
        tab.reload()
        tab.get_by_title("查看或选择资料").click()
        panel.get_by_title(title).filter(has_text="个片段").click()
        expect(panel.get_by_role("article").first).to_contain_text(body)
        expect(start).to_have_count(0)
        assert len(db.list_documents(owner)) == 1
    print("PASS model revision, cancellation, explicit replacement, stale plan, mobile, one rebuild", flush=True)
