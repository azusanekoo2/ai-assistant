"""浏览器导出真实收藏。全量与跨页筛选、版本冲突、中断、切换账号、移动端。"""

import json
import re
import secrets

from playwright.sync_api import expect

from tests.browser.groups import button
from tests.container.pdf_fixture import pdf


def verify_bookmark_export(tab, base, register, embed, capture):
    import bookmark_store
    import db
    import rag

    tab.goto(base)
    register(tab, "download_marks", secrets.token_hex(10))
    owner = db.get_user_by_username("download_marks")["id"]
    before = sum(embed.calls.values())
    raw = pdf("Start maintenance", "", "check battery")
    parts, job = rag._prepare_upload(owner, "维护.pdf", raw, True)
    with db.get_conn() as conn:
        job.claim(conn)
    pid = db.create_document_with_chunks(owner, "维护.pdf", len(raw), "", parts, None, upload=job)["id"]
    doc = db.create_document_with_chunks(
        owner, "交接.md", 400, "old", [f"交班事项第 {i} 条" for i in range(1, 13)], [[1.]] * 12,
    )["id"]
    for n in range(1, 13):
        bookmark_store.create(owner, doc, n, f"核对 8%_B · 私人批注 {n}" if n <= 10 else "")
    item = bookmark_store.create(owner, pid, 1, "核对 8%_B · 其他文件")
    expected = bookmark_store.locate(owner, doc, 1)
    tab.reload()
    tab.get_by_role("textbox", name="消息").fill("未提交的草稿")
    calls = []
    downloads = []
    tab.on("request", lambda r: calls.append(r) if "/api/bookmarks/export" in r.url else None)
    tab.on("download", downloads.append)
    tab.get_by_title("查看或选择资料").click()
    library = tab.get_by_role("dialog", name="资料库", exact=True)
    library.get_by_label("选择 交接.md", exact=True).check()
    library.get_by_title("我的收藏").click()
    listing = tab.get_by_role("dialog", name="我的收藏", exact=True)
    entry = listing.get_by_title("导出收藏")
    dlg = tab.get_by_role("dialog", name="导出收藏", exact=True)
    notes = dlg.get_by_label("附上私人备注")
    content = dlg.get_by_label("附上原文片段")
    txt = button(dlg, "下载 TXT")
    structured = button(dlg, "下载 JSON")
    again = button(dlg, "重新核对")
    expect(listing).to_contain_text("1–8 / 13 条")
    assert not calls

    def download(which, ext):
        with tab.expect_download() as event:
            which.click()
        saved = event.value
        assert re.fullmatch(r"bookmarks-\d{8}T\d{6}Z\." + ext, saved.suggested_filename)
        body = saved.path().read_text(encoding="utf-8")
        saved.delete()
        for private in (owner, doc, pid, item["id"], expected["id"], "未提交的草稿", calls[-1].post_data_json["plan_id"]):
            assert private not in body
        return body

    path = "**/api/bookmarks/export"
    tab.route(path + "/preview", lambda r: r.fulfill(status=503), times=1)
    entry.click()
    expect(dlg.get_by_role("alert")).to_contain_text("无法核对导出范围")
    expect(txt).to_have_count(0)
    again.click()
    expect(dlg).to_contain_text("13 条收藏 · 2 份资料 · 11 条备注")
    expect(notes).not_to_be_checked()
    expect(content).not_to_be_checked()
    assert all(r.url.endswith("/preview") for r in calls)
    capture(tab, "bookmark-export")
    plain = download(txt, "txt")
    assert plain.count("收藏于") == 13 and "PDF 第 1、3 页" in plain
    for word in ("核对", "交班事项", "批注", "Start maintenance", "check battery"):
        assert word not in plain
    content.check()
    data = json.loads(download(structured, "json"))
    assert len(data["bookmarks"]) == 13
    assert data["bookmarks"][0]["pdf_pages"] == [1, 3]
    assert "check battery" in data["bookmarks"][0]["content"]
    assert all("note" not in record for record in data["bookmarks"])
    dlg.get_by_title("关闭导出").click()
    listing.get_by_label("仅所选 1 份资料").check()
    listing.get_by_label("仅看有备注").check()
    listing.get_by_label("搜索备注、文件名或原文", exact=True).fill("  8%_b ")
    expect(listing).to_contain_text("1–8 / 10 条")
    listing.get_by_title("下一页收藏").click()
    expect(listing).to_contain_text("9–10 / 10 条")
    entry.click()
    expect(dlg).to_contain_text("10 条收藏 · 1 份资料 · 10 条备注")
    expect(content).not_to_be_checked()
    expect(notes).not_to_be_checked()
    assert calls[-1].post_data_json == {"document_ids": [doc], "only_notes": True, "query": "8%_b"}
    tab.set_viewport_size({"width": 320, "height": 568})
    notes.tap()
    expect(structured).to_be_in_viewport()
    assert dlg.evaluate("d => [d, d.firstElementChild].every(e => e.scrollWidth <= e.clientWidth)")
    capture(tab, "bookmark-export-mobile")
    filtered = json.loads(download(structured, "json"))
    assert filtered["summary"] == {"total": 10, "document_count": 1, "include_content": False, "include_notes": True}
    assert all("content" not in row and row["filename"] == "交接.md" for row in filtered["bookmarks"])
    assert filtered["bookmarks"][-1]["note"] == expected["note"]
    for call in calls:
        assert call.method == "POST" and "?" not in call.url
        assert "offset" not in call.post_data_json and "limit" not in call.post_data_json
        assert call.headers["authorization"].startswith("Bearer ")
    bookmark_store.update(owner, expected["id"], 1, "核对 8%_B · 另一页刚改过")
    txt.tap()
    expect(dlg.get_by_role("alert")).to_contain_text("已变化")
    expect(structured).to_have_count(0)
    assert len(downloads) == 3
    again.tap()
    expect(notes).not_to_be_checked()
    notes.tap()
    assert "另一页刚改过" in download(txt, "txt")
    tab.route(path, lambda r: r.fulfill(status=503), times=1)
    txt.tap()
    expect(dlg.get_by_role("alert")).to_contain_text("导出失败")
    assert len(downloads) == 4
    held = []
    tab.route(path, lambda r: held.append(r), times=2)
    with tab.expect_request(path):
        txt.tap()
    expect(structured).to_be_disabled()
    expect(notes).to_be_disabled()
    dlg.get_by_title("取消下载").tap()
    held[0].fulfill(body="cancelled", content_type="text/plain")
    expect(dlg).to_have_count(0)
    expect(listing).to_contain_text("9–10 / 10 条")
    tab.set_viewport_size({"width": 1280, "height": 800})
    entry.click()
    expect(notes).not_to_be_checked()
    notes.check()
    second = tab.context.new_page()
    second.goto(base)
    with tab.expect_request(path):
        txt.click()
    second.get_by_title("退出登录").click()
    expect(tab.get_by_text("登录知识助手")).to_be_visible()
    register(second, "download_other", secrets.token_hex(10))
    expect(tab.get_by_title("查看或选择资料")).to_be_visible()
    held[1].fulfill(body="另一页刚改过", content_type="text/plain")
    tab.get_by_title("查看或选择资料").click()
    library.get_by_title("我的收藏").click()
    expect(listing).to_contain_text("还没有收藏")
    expect(entry).to_be_disabled()
    expect(tab.locator("body")).not_to_contain_text("另一页刚改过")
    listing.get_by_title("关闭收藏").click()
    library.get_by_title("关闭资料库").click()
    expect(tab.get_by_role("textbox", name="消息")).to_have_value("")
    assert len(downloads) == 4
    assert not db.list_sessions(owner) and sum(embed.calls.values()) == before
    second.close()
    print("PASS bookmark downloads, all filtered pages, independent fields, PDF, stale plan, mobile, cancel, logout", flush=True)
