"""大资料库查重的分组边界、翻页、重试与过期保护。"""

import re

from playwright.sync_api import expect

from tests.browser.library_pages import RESOLVE, button, key, seed, title


def verify_duplicate_pages(tab, base, register, embed, capture):
    import db

    before = sum(embed.calls.values())
    uid = seed(tab, base, register, "duplicate_pages", "dup-")
    with db.get_conn() as conn:
        # 从新到旧有一组 21 份和 38 组各两份。大组跨三页，与普通组共享它的最后一页。
        conn.executemany(
            """UPDATE doc_chunks SET content = ?
               WHERE doc_id IN (SELECT id FROM documents WHERE user_id = ? AND id = ?)""",
            ((f"交接编号 {min(i // 2, 38):02}", uid, key(i, "dup-")) for i in range(97)),
        )
    scans, resolutions = [], []

    def observe(req):
        if "/api/documents/duplicates" in req.url:
            scans.append(req.url)
        if "/api/documents/resolve" in req.url:
            resolutions.append(req.post_data_json["document_ids"])

    tab.on("request", observe)
    tab.reload()
    tab.get_by_title("查看或选择资料").click()
    panel = tab.get_by_role("dialog", name="资料库", exact=True)
    rows = panel.get_by_role("checkbox", name=re.compile("^选择 现场登记"))
    page = panel.get_by_label("重复资料页码", exact=True)
    nav = panel.get_by_role("navigation", name="重复资料翻页")
    prev = button(panel, "上一页重复资料")
    next_page = button(panel, "下一页重复资料")

    def row(i):
        return panel.get_by_label("选择 " + title(i), exact=True)

    def read(n, hi, lo):
        expect(page).to_have_value(str(n))
        expect(rows).to_have_count(hi - lo + 1)
        names = rows.evaluate_all("(nodes) => nodes.map(node => node.getAttribute('aria-label'))")
        assert names == ["选择 " + title(i) for i in range(hi, lo - 1, -1)]

    def jump(i):
        page.fill(str(i))
        button(nav, "跳转").click()

    # 首页刷新慢于查重防抖时，仍应等目录就绪再扫描一次，不得用旧目录提前发起查重。
    refreshes = []
    tab.route("**/api/documents?limit=40", lambda route: refreshes.append(route), times=1)
    with tab.expect_request("**/api/documents?limit=40"):
        button(panel, "查找重复").click()
    tab.wait_for_timeout(350)
    assert not scans, "目录仍在刷新，已提前发起查重"
    with tab.expect_response("**/api/documents/duplicates") as summary:
        refreshes[0].continue_()
    assert set(summary.value.json()) == {"groups", "skipped"}
    read(1, 96, 87)
    expect(panel.get_by_text("重复资料 · 39 组")).to_be_visible()
    expect(prev).to_be_disabled()
    expect(nav).to_contain_text("/ 10 页")
    expect(panel.get_by_text("第 1 组 · 21 份 · 本页第 1–10 份")).to_be_visible()
    assert resolutions == [[key(i, "dup-") for i in range(96, 86, -1)]]
    row(96).check()
    next_page.click()
    read(2, 86, 78)
    expect(panel.get_by_text("第 1 组 · 21 份 · 本页第 11–19 份")).to_be_visible()

    tab.route(RESOLVE, lambda route: route.fulfill(status=503), times=1)
    next_page.click()
    expect(panel.get_by_role("alert")).to_contain_text("查找失败")
    expect(rows).to_have_count(0)
    button(panel, "重试").click()
    read(3, 77, 68)
    expect(panel.get_by_text("第 1 组 · 21 份 · 本页第 20–21 份")).to_be_visible()
    expect(panel.get_by_text("第 2 组 · 2 份", exact=True)).to_be_visible()
    capture(tab, "duplicate-pages")
    jump(12)
    expect(row(77)).to_be_visible()
    jump(10)
    read(10, 7, 0)
    expect(next_page).to_be_disabled()
    row(0).check()
    expect(button(panel, "对比资料")).to_be_enabled()
    jump(1)
    read(1, 96, 87)
    expect(row(96)).to_be_checked()
    expect(button(panel, "对比资料")).to_be_enabled()

    # 在翻到第 10 页之前删除倒数第二组的一个成员。另一成员不能作为一整组展示。
    assert db.delete_document(key(3, "dup-"), uid)
    jump(10)
    expect(panel.get_by_text("资料已有更新。", exact=False)).to_be_visible()
    expect(rows).to_have_count(6)
    expect(row(2)).to_have_count(0)
    expect(row(0)).to_be_checked()
    expect(panel.get_by_text("第 39 组 · 2 份", exact=True)).to_be_visible()
    assert len(scans) == 1
    assert all(1 <= len(ids) <= 10 and len(ids) == len(set(ids)) for ids in resolutions)
    assert all(url.endswith("/duplicates") for url in scans)
    button(panel, "刷新资料").click()
    expect(panel.get_by_text("重复资料 · 38 组")).to_be_visible()
    expect(page).to_have_value("10")
    expect(panel.get_by_text("资料已有更新。", exact=False)).to_have_count(0)
    expect(panel.get_by_text("第 38 组 · 2 份", exact=True)).to_be_visible()
    assert len(scans) == 2

    tab.set_viewport_size({"width": 320, "height": 568})
    expect(nav).to_be_in_viewport()
    expect(prev).to_be_in_viewport()
    assert nav.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    prev.click()
    read(9, 17, 8)
    capture(tab, "duplicate-pages-mobile")
    tab.set_viewport_size({"width": 1280, "height": 800})

    held = []
    tab.route(RESOLVE, lambda route: held.append(route), times=1)
    with tab.expect_request(RESOLVE):
        prev.click()
    expect(rows).to_have_count(0)
    button(panel, "返回全部").click()
    expect(rows).to_have_count(40)
    held[0].fulfill(json={"documents": [{"id": "foreign", "filename": "迟到的文件"}]})
    expect(panel.get_by_text("迟到的文件")).to_have_count(0)
    expect(panel.get_by_role("navigation", name="资料翻页", exact=True)).to_be_visible()
    button(panel, "用所选资料提问").click()
    expect(tab.get_by_title(title(96) + "、" + title(0), exact=True)).to_be_visible()
    assert sum(embed.calls.values()) == before
    print("PASS 39 duplicate groups, bounded resolution, split group, jump, retry, stale page, selection, mobile", flush=True)
