"""批量导入检查。核对实际请求数量、同批去重、并发变更和离开页面。"""

import os
import secrets
from unittest.mock import patch

from playwright.sync_api import expect

from tests.container.pdf_fixture import pdf

INSPECT = "**/api/documents/import/inspect"
CONFIRM = "**/api/documents/import/confirm"


def file(name, data):
    return {"name": name, "mimeType": "text/plain", "buffer": data if isinstance(data, bytes) else data.encode()}


def open_review(tab):
    tab.get_by_role("dialog", name="资料库", exact=True).get_by_role("button", name="导入前检查").click()
    review = tab.get_by_role("dialog", name="导入前检查", exact=True)
    expect(review).to_be_visible()
    return review


def select_files(tab, review, files):
    with tab.expect_file_chooser() as chooser:
        review.get_by_role("button", name="选择文件并检查").click()
    chooser.value.set_files(files)


def verify_import_review(tab, base, register, embed, capture):
    import db

    tab.goto(base)
    register(tab, "review_upload", secrets.token_hex(9))
    uid = db.get_user_by_username("review_upload")["id"]
    previous = sum(embed.calls.values())
    requests = []

    def record(r):
        if r.method == "POST" and "/api/documents" in r.url:
            requests.append(r.url.split("/api/documents", 1)[1])

    tab.on("request", record)
    tab.get_by_title("打开资料库").click()
    library = tab.get_by_role("dialog", name="资料库", exact=True)
    review = open_review(tab)
    expect(review).to_contain_text("检查不入库")
    files = [
        file("制度.txt", "复核七月排班。"), file("制度新文件名.md", "\ufeff复核七月排班。\n"),
        file("备件清单.txt", "电源和适配器".encode("gb18030")), file("无法识别.pdf", b"broken"),
        file("图像.png", b"unsupported"), file("需要核对.txt", b"broken\xff"), file("英文.pdf", pdf("Section One")),
    ]
    select_files(tab, review, files)
    rows = review.get_by_role("article")
    status = review.get_by_role("status")
    consent = review.get_by_role("checkbox", name="同意将所选文件")
    submit = review.get_by_role("button", name="确认导入")
    expect(status).to_contain_text("已选 3 / 7 份 · 3 个片段")
    expect(status).to_contain_text("2 份失败")
    expect(rows).to_have_count(7)
    expect(rows.nth(1)).to_contain_text("与第 1 份内容相同")
    expect(rows.nth(4)).to_contain_text("仅支持")
    expect(rows.nth(5).get_by_role("checkbox")).not_to_be_checked()
    expect(rows.nth(5)).to_contain_text("替代字符")
    expect(rows.nth(6)).to_contain_text("PDF")
    expect(rows.nth(2)).to_contain_text("GB18030")
    rows.nth(2).locator("summary").click()
    expect(rows.nth(2).get_by_text("电源和适配器", exact=True)).to_be_in_viewport()
    expect(submit).to_be_disabled()
    capture(tab, "import-review")
    consent.check()
    expect(submit).to_be_enabled()
    rows.nth(1).get_by_role("checkbox").check()
    expect(rows.nth(0).get_by_role("checkbox")).not_to_be_checked()
    expect(consent).not_to_be_checked()
    expect(submit).to_be_disabled()
    assert requests == ["/import/inspect"] * 6
    assert sum(embed.calls.values()) == previous
    assert not db.list_documents(uid)
    consent.check()
    submit.click()
    expect(review).to_have_count(0)
    expect(library.get_by_role("checkbox", name="选择 制度新文件名.md", exact=True)).to_be_visible()
    expect(library.get_by_role("checkbox", name="选择 备件清单.txt", exact=True)).to_be_visible()
    expect(library.get_by_role("checkbox", name="选择 英文.pdf", exact=True)).to_be_visible()
    assert requests == ["/import/inspect"] * 6 + ["/import/confirm"] * 3
    assert sum(embed.calls.values()) == previous + 3
    assert sorted(d["filename"] for d in db.list_documents(uid)) == sorted(["制度新文件名.md", "备件清单.txt", "英文.pdf"])

    review = open_review(tab)
    select_files(tab, review, files[:2])
    expect(status).to_contain_text("已选 0 / 2 份")
    expect(rows.first).to_contain_text("已存在「制度新文件名.md」")
    expect(submit).to_be_disabled()
    review.get_by_label("仅关键词", exact=True).check()
    expect(status).to_contain_text("已选 1 / 2 份")
    expect(rows.first).to_contain_text("另一种索引已有")
    expect(submit).to_be_enabled()
    expect(consent).to_have_count(0)
    assert requests.count("/import/inspect") == 8
    submit.click()
    expect(library.get_by_role("checkbox", name="选择 制度.txt", exact=True)).to_be_visible()
    assert requests.count("/import/confirm") == 4
    assert sum(embed.calls.values()) == previous + 3
    assert len(db.list_documents(uid)) == 4
    review = open_review(tab)
    select_files(tab, review, [file("配置变更.txt", "变更模型版本之前")])
    consent.check()
    with patch.dict(os.environ, EMBEDDING_REVISION="model-changed"):
        with tab.expect_response(CONFIRM) as stale:
            submit.click()
        assert stale.value.status == 409
    expect(library.get_by_role("alert")).to_contain_text("请重新检查后确认")
    expect(library.get_by_text("重新上传", exact=True)).to_have_count(0)
    assert sum(embed.calls.values()) == previous + 3
    assert len(db.list_documents(uid)) == 4
    assert requests.count("/import/confirm") == 5 and "" not in requests and "/keyword" not in requests
    print("PASS checked import, PDF, GB18030, duplicate name choice, consent, prior index, keyword, stale plan", flush=True)


def verify_review_guards(tab, base, register, embed, capture):
    import db
    import import_review

    tab.goto(base)
    register(tab, "inspect_owner", secrets.token_hex(8))
    uid = db.get_user_by_username("inspect_owner")["id"]
    before = sum(embed.calls.values())
    tab.get_by_title("打开资料库").click()
    review = open_review(tab)
    requests = []
    tab.on("request", lambda r: requests.append(r.url) if "/api/documents/import/" in r.url else None)
    held = []
    tab.route(INSPECT, lambda route: held.append(route), times=2)
    with tab.expect_request(INSPECT):
        select_files(tab, review, [file("私有.txt", "旧文专用词"), file("延迟.txt", "延迟"), file("排队.txt", "排队")])
    expect(review.get_by_role("status")).to_contain_text("已检查 0 / 3 份")
    expect(review.get_by_role("button", name="确认导入")).to_be_disabled()
    review.get_by_role("button", name="停止检查").click()
    expect(review).to_have_count(0)
    assert len(held) == 2
    stale = import_review.inspect(uid, "私有.txt", "旧文专用词".encode())
    held[0].fulfill(json=stale)
    held[1].fulfill(status=503)
    assert len(requests) == 2 and not db.list_documents(uid)

    review = open_review(tab)
    select_files(tab, review, [file("更新.txt", "只处理新选择")])
    expect(review.get_by_role("status")).to_contain_text("已选 1 / 1 份")
    expect(review).not_to_contain_text("私有.txt")
    review.get_by_label("同意将所选文件").check()
    review.get_by_label("仅关键词", exact=True).check()
    review.get_by_label("语义和关键词", exact=True).check()
    expect(review.get_by_label("同意将所选文件")).not_to_be_checked()

    other = tab.context.new_page()
    other.goto(base)
    expect(other.get_by_title("退出登录")).to_be_visible()
    tab.route(INSPECT, lambda route: held.append(route), times=1)
    with tab.expect_request(INSPECT):
        review.get_by_role("button", name="重新检查").click()
    expect(review.get_by_text("停止检查", exact=True)).to_be_visible()
    other.get_by_title("退出登录").click()
    expect(tab.get_by_text("登录知识助手")).to_be_visible()
    register(other, "inspect_other", secrets.token_hex(8))
    expect(tab.get_by_title("打开资料库")).to_be_visible()
    held[2].fulfill(json=stale)
    expect(tab.get_by_role("dialog")).to_have_count(0)
    tab.get_by_title("打开资料库").click()
    review = open_review(tab)
    expect(review.get_by_role("article")).to_have_count(0)
    expect(tab.locator("body")).not_to_contain_text("旧文专用词")
    assert all(value.endswith("/inspect") for value in requests)
    assert not db.list_documents(uid) and sum(embed.calls.values()) == before
    capture(tab, "import-review-empty")
    other.close()
    print("PASS stop inspection, no files replayed, fee choice cleared, no old review after account switch", flush=True)


def verify_review_mobile(tab, base, register, embed, capture):
    import db

    before = sum(embed.calls.values())
    with patch.dict(os.environ, EMBEDDING_API_KEY=""):
        tab.goto(base)
        register(tab, "review_mobile", secrets.token_hex(8))
        tab.set_viewport_size({"width": 320, "height": 568})
        uid = db.get_user_by_username("review_mobile")["id"]
        tab.get_by_title("查看或选择资料").tap()
        review = open_review(tab)
        expect(review.get_by_label("语义和关键词", exact=True)).to_be_disabled()
        expect(review.get_by_label("仅关键词", exact=True)).to_be_checked()
        long_name = "追加校对记录" * 12 + ".md"
        files = [file(f"工作周报-{i}.md", f"第 {i} 周例行校对，周五完成。") for i in range(8)]
        files.append(file(long_name, ("样本编号" + "W87" * 500).encode("utf-32")))
        select_files(tab, review, files)
        status = review.get_by_role("status")
        submit = review.get_by_role("button", name="确认导入")
        expect(status).to_contain_text("已选 9 / 9 份")
        review.get_by_title("下一页文件").tap()
        expect(review.get_by_role("article")).to_have_count(1)
        expect(review).to_contain_text(long_name)
        expect(review).to_contain_text("UTF-32")
        expect(review).to_contain_text("查看样本 · 3 段")
        review.locator("summary").tap()
        expect(review.get_by_text("片段 1", exact=True)).to_be_in_viewport()
        assert review.evaluate("d => [d,...d.querySelectorAll('article,header,footer,section')].every(e => e.scrollWidth <= e.clientWidth)")
        expect(submit).to_be_in_viewport()
        capture(tab, "import-review-mobile")
        review.get_by_role("article").get_by_role("checkbox").uncheck()
        review.get_by_title("上一页文件").tap()
        expect(status).to_contain_text("已选 8 / 9 份")
        assert not db.list_documents(uid)
        submit.tap()
        expect(review).to_have_count(0)
        library = tab.get_by_role("dialog", name="资料库", exact=True)
        expect(library.get_by_role("checkbox", name="选择 工作周报", exact=False)).to_have_count(8)
        assert all(d["index_mode"] == "keyword" for d in db.list_documents(uid))
        assert all(d["filename"] != long_name for d in db.list_documents(uid))
        assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert sum(embed.calls.values()) == before
    print("PASS mobile inspection, 9 files, pagination, long name, samples, manual opt-out and zero embeddings", flush=True)


def verify_review_async(tab, base, register, embed, capture):
    import db
    import rag

    tab.goto(base)
    register(tab, "review_async", secrets.token_hex(8))
    uid = db.get_user_by_username("review_async")["id"]
    body = "多批次检查文件，分段之后按回执查询状态。" * 1100
    chunks = rag.split_text(body)
    first = chunks[0]
    assert len(chunks) > rag.EMBED_BATCH_SIZE and not embed.calls[first]
    embed.block(first)
    seen = []
    tab.on("request", lambda r: seen.append(r.url) if r.url.endswith("/import/confirm") else None)
    tab.get_by_title("打开资料库").click()
    review = open_review(tab)
    select_files(tab, review, [file("批次核对.md", body)])
    expect(review.get_by_role("status")).to_contain_text(f"{len(chunks)} 个片段")
    expect(review).to_contain_text(f"预计 {(len(chunks) + 31) // 32} 批向量请求")
    review.get_by_label("同意将所选文件").check()
    with tab.expect_response(CONFIRM) as receipt:
        review.get_by_role("button", name="确认导入").click()
    assert receipt.value.status == 202
    assert receipt.value.request.headers["prefer"] == "respond-async"
    task = receipt.value.json()["upload_id"]
    assert embed.started[first].wait(4)
    expect(tab.get_by_role("progressbar")).to_be_visible()
    tab.reload()
    expect(tab.get_by_role("progressbar")).to_be_visible()
    expect(tab.get_by_text("正在建立索引，将自动更新")).to_be_visible()
    with tab.expect_response("**/api/documents/uploads/" + task, timeout=15000):
        embed.gates[first].set()
    expect(tab.get_by_text("文档资料（1）", exact=True)).to_be_visible(timeout=15000)
    assert len(seen) == embed.calls[first] == 1
    assert db.list_documents(uid)[0]["chunk_count"] == len(chunks)
    capture(tab, "import-review-complete")
    print("PASS checked multi-batch 202, reload with progress, one file confirmation and one indexing job", flush=True)
