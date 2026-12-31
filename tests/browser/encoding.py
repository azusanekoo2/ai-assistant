"""检查浏览器真实文件字节、预检种类、服务端解码与原文搜索。"""

import secrets

from playwright.sync_api import expect

from tests.browser.import_review import file


def verify_text_encodings(tab, base, register, embed, capture):
    before = sum(embed.calls.values())
    tab.goto(base)
    register(tab, "encodings", secrets.token_hex(8))
    tab.get_by_title("打开资料库").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    panel.get_by_role("checkbox", name="新文件仅按关键词导入").check()
    raw = ("人员排班信息 𠮷 🧭\n" + "每周一汇总上周巡检记录。\n" * 12000).encode("utf-16")
    assert len(raw) > 256 * 1024
    name = "值班工作资料.txt"
    files = panel.locator('input[type="file"]')
    sent = []
    tab.on("request", lambda req: sent.append(req.url) if req.url.endswith("/documents/keyword") else None)
    with tab.expect_response("**/documents/keyword/preflight") as first:
        with tab.expect_response("**/documents/keyword") as added:
            files.set_input_files(file(name, raw))
    assert first.value.request.post_data_json["kind"] == "utf16"
    assert first.value.json() == {"status": "missing"}
    record = added.value.json()
    assert not record["reused"]
    expect(panel.get_by_title(name, exact=True).filter(has_text="个片段")).to_be_visible()
    with tab.expect_response("**/documents/keyword/preflight") as second:
        files.set_input_files(file("重新命名.md", raw))
    assert second.value.json()["document"] == {**record, "reused": True}
    expect(panel.get_by_text("内容已存在", exact=False)).to_be_visible()
    assert len(sent) == 1
    # 另一编码只需完整核对一次。第三份使用不同编码，第四份仅做摘要查询。
    variant = raw.decode("utf-16").encode()
    assert len(variant) > 256 * 1024
    with tab.expect_response("**/documents/keyword/preflight") as third:
        with tab.expect_response("**/documents/keyword") as reused:
            files.set_input_files(file("同文不同编码.md", variant))
    assert third.value.request.post_data_json["kind"] == "text"
    assert third.value.json() == {"status": "missing"}
    assert reused.value.json() == {**record, "reused": True}
    with tab.expect_response("**/documents/keyword/preflight") as last:
        files.set_input_files(file("仅改名.txt", variant))
    assert last.value.json()["document"] == {**record, "reused": True}
    assert len(sent) == 2
    panel.get_by_label("搜索文件名或正文", exact=True).fill("人员排班信息")
    article = panel.get_by_role("article").first
    expect(article).to_contain_text("人员排班信息 𠮷 🧭")
    expect(article.locator("mark").first).to_have_text("人员排班信息")
    assert "\ufffd" not in article.inner_text()
    assert sum(embed.calls.values()) == before
    assert len(sent) == 2
    capture(tab, "wide-text")
    print("PASS UTF-16 and UTF-8, 4 selections with only 2 file uploads, digest reuse, supplementary characters, keyword search and no embeddings", flush=True)
