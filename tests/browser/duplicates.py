"""核对旧版相同正文、不同索引及副本删除时的分组变化。"""

from playwright.sync_api import expect


def verify_duplicates(tab, embed, capture):
    import db
    import upload_index

    def seed(name, chunks, *, keyword=False):
        job = None
        if keyword:
            job = upload_index.Upload.prepare(uid, chunks, "", "", keyword_only=True)
            with db.get_conn() as conn:
                job.claim(conn)
        return db.create_document_with_chunks(
            uid, name, 400, "" if keyword else "旧模型", chunks,
            None if keyword else [[0.8, 0.5]] * len(chunks), upload=job,
        )["id"]

    uid = db.get_user_by_username("focus")["id"]
    text = ["工作规范", "配件数量需要两人核对。", "完成记录"]
    original = seed("设备核对.md", text)
    duplicate = seed("离线副本.txt", text, keyword=True)
    seed("设备核对修订.md", [text[0], "配件只需一人核对。", text[2]])
    seed("排班表.txt", ["周五晚班请提前到场。"])
    seed("排班表备份.md", ["周五晚班请提前到场。"])
    related = db.create_session(uid)["id"]
    db.add_message(related, "user", "核对设备登记", user_id=uid,
                   document_scope=[{"id": duplicate, "filename": "离线副本.txt"}])
    db.add_message(related, "assistant", "参照设备登记要求", user_id=uid,
                   sources=[{"type": "doc", "doc_id": duplicate, "filename": "离线副本.txt",
                             "chunk_index": i, "content": text[i - 1]} for i in (1, 2)])
    total = len(db.list_documents(uid))
    calls = sum(embed.calls.values())
    requests = []
    tab.on("request", lambda r: requests.append(r.method) if "/api/documents/duplicates" in r.url else None)
    tab.set_viewport_size({"width": 1280, "height": 800})
    tab.reload()
    tab.get_by_title("查看或选择资料").click()
    dialog = tab.get_by_role("dialog", name="资料库")
    review = dialog.get_by_role("button", name="查找重复")
    expect(review).to_be_enabled()
    assert not requests

    def open_doc(name):
        dialog.locator("button").filter(has_text=name).first.click()
        expect(dialog.get_by_role("heading", name=name)).to_be_visible()

    # 首次请求失败，点重试恢复，不得回退成全部文档。
    tab.route("**/api/documents/duplicates", lambda r: r.fulfill(status=503), times=1)
    review.click()
    expect(dialog.get_by_role("alert")).to_contain_text("查找失败")
    expect(dialog.get_by_role("checkbox", name="选择 设备核对修订.md")).to_have_count(0)
    dialog.get_by_role("button", name="重试", exact=True).click()
    expect(dialog.get_by_text("重复资料 · 2 组")).to_be_visible()
    expect(dialog.get_by_role("checkbox", name="选择 设备核对修订.md")).to_have_count(0)
    expect(dialog.get_by_role("checkbox", name="选择 设备核对.md")).to_have_count(1)
    open_doc("离线副本.txt")
    expect(dialog.get_by_text(text[1], exact=True)).to_be_visible()
    capture(tab, "duplicate-review")
    dialog.get_by_title("重命名文档").click()
    dialog.get_by_label("文件名", exact=True).fill("另一份.txt")
    dialog.get_by_title("保存文件名").click()
    expect(dialog.get_by_role("heading", name="另一份.txt")).to_be_visible()
    expect(dialog.get_by_role("checkbox", name="选择 另一份.txt")).to_be_visible()
    assert requests == ["GET", "GET"]

    dialog.get_by_title("删除这份文档").click()
    confirm = tab.get_by_role("dialog", name="删除文档？")
    expect(confirm).to_contain_text("1 个会话使用过这份资料")
    expect(confirm).to_contain_text("已选用 1 次 · 1 条回答引用")
    expect(confirm).to_contain_text("核对设备登记")
    capture(tab, "remove-references")
    confirm.get_by_role("button", name="取消").click()
    expect(dialog.get_by_text("重复资料 · 2 组")).to_be_visible()
    assert len(db.list_documents(uid)) == total
    dialog.get_by_title("删除这份文档").click()
    tab.get_by_role("button", name="确认删除").click()
    expect(dialog.get_by_text("重复资料 · 1 组")).to_be_visible()
    ids = {d["id"] for d in db.list_documents(uid)}
    assert original in ids and duplicate not in ids and len(ids) == total - 1
    assert db.get_messages(related, user_id=uid)[-1]["sources"][0]["doc_id"] == duplicate
    expect(dialog.get_by_role("checkbox", name="选择 设备核对.md")).to_have_count(0)
    assert requests == ["GET"] * 3
    tab.set_viewport_size({"width": 320, "height": 568})
    expect(dialog.get_by_text("第 1 组 · 2 份")).to_be_in_viewport()
    assert dialog.evaluate("d => d.scrollWidth <= d.clientWidth")
    capture(tab, "duplicate-review-mobile")
    open_doc("排班表备份.md")
    expect(dialog.get_by_text("周五晚班请提前到场。", exact=True)).to_be_in_viewport()
    dialog.get_by_title("返回列表").click()
    dialog.get_by_role("button", name="返回全部").click()
    expect(dialog.get_by_text("最近上传")).to_be_visible()

    # 延迟处理用户离开后的查重响应，必须保留后续字面搜索。
    held = []
    tab.route("**/api/documents/duplicates", lambda r: held.append(r), times=1)
    with tab.expect_request("**/api/documents/duplicates"):
        review.click()
    dialog.get_by_label("搜索文件名或正文").fill("修订")
    expect(dialog.get_by_role("checkbox", name="选择 设备核对修订.md")).to_be_visible()
    assert len(held) == 1
    held[0].fulfill(status=200, json={"groups": [], "skipped": 0})
    expect(dialog.get_by_text("搜索结果")).to_be_visible()
    expect(dialog.get_by_role("checkbox", name="选择 设备核对修订.md")).to_be_visible()
    tab.keyboard.press("Escape")
    assert sum(embed.calls.values()) == calls
    print("PASS duplicate review, retry, rename, delete one, stale result, mobile, unchanged embeddings", flush=True)
