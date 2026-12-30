"""真实浏览器下载整段会话，核对页外消息、账号私有信息、旧版本、取消和小屏布局。"""

import json
import re
import secrets
from playwright.sync_api import expect


def verify_export(tab, base, register, embed, capture):
    import db

    tab.goto(base)
    register(tab, "conversation_export", secrets.token_hex(10))
    owner = db.get_user_by_username("conversation_export")["id"]
    sid = db.create_session(owner, "项目内部对话")["id"]
    before = sum(embed.calls.values())

    def add(role, content, **kwargs):
        db.add_message(sid, role, content, user_id=owner, **kwargs)

    add("user", "不在最近三十条的第一问", document_scope=[{"id": "private-id", "filename": "内部.md"}])
    add("assistant", "第一个回复，包含 📌", sources=[
        {"type": "doc", "doc_id": "private-id", "filename": "内部.md", "content": "引用摘录", "chunk_index": 7},
        {"type": "web", "title": "来源", "url": "https://docs.example.org/private-path", "content": "文章摘要"},
    ], trace={"steps": [{"name": "private-tool"}]})
    for i in range(32):
        add("user", f"第 {i + 2} 轮问题")
        add("assistant", f"第 {i + 2} 轮回答")
    add("user", "停止前的问题")
    add("assistant", "未完成的答复", trace={"finish_status": "stopped"})

    tab.reload()
    field = tab.get_by_role("textbox", name="消息")
    field.fill("不要导出未发送的草稿")
    requests = []
    downloads = []
    tab.on("request", lambda request: requests.append(request) if "/export?" in request.url else None)
    tab.on("download", downloads.append)
    row = tab.locator(f'aside [data-session-id="{sid}"]')
    row.hover()
    row.get_by_title("管理对话").click()
    dialog = tab.get_by_role("dialog", name="管理对话")
    opening = dialog.get_by_role("button", name="导出对话")
    sources = dialog.get_by_label("附上资料范围和引用片段", exact=False)
    text = dialog.get_by_role("button", name="下载 TXT")
    structured = dialog.get_by_role("button", name="下载 JSON")
    expect(dialog).to_contain_text("68 条消息")
    opening.click()
    expect(sources).not_to_be_checked()
    expect(tab.locator("main")).not_to_contain_text("不在最近三十条")
    dialog.get_by_label("对话标题").fill("修改了标题")
    expect(text).to_be_disabled()
    dialog.get_by_label("对话标题").fill("项目内部对话")
    expect(text).to_be_enabled()
    assert requests == []
    capture(tab, "session-export")

    def download(button, fmt):
        with tab.expect_download() as event:
            button.click()
        item = event.value
        assert re.fullmatch(r"conversation-\d{8}T\d{6}Z\." + fmt, item.suggested_filename), item.suggested_filename
        body = item.path().read_text(encoding="utf-8")
        item.delete()
        for private in ("private-id", "private-path", "private-tool", "不要导出未发送的草稿", sid, owner):
            assert private not in body
        assert requests[-1].method == "GET" and "revision=" in requests[-1].url
        assert requests[-1].headers["authorization"].startswith("Bearer ")
        return body

    content = download(text, "txt")
    assert "不在最近三十条的第一问" in content and "第一个回复，包含 📌" in content and "助手（已停止）" in content
    assert "引用摘录" not in content and "内部.md" not in content
    assert "include_sources=false" in requests[-1].url
    sources.check()
    tab.set_viewport_size({"width": 320, "height": 568})
    assert dialog.evaluate("d => [d, d.firstElementChild].every(n => n.scrollWidth <= n.clientWidth)")
    capture(tab, "session-export-mobile")
    data = json.loads(download(structured, "json"))
    assert data["include_sources"] is True and data["session"]["message_count"] == len(data["messages"]) == 68
    assert data["messages"][1]["sources"][0]["content"] == "引用摘录"
    assert data["messages"][1]["sources"][1]["site"] == "docs.example.org"
    assert data["messages"][-1]["finish_status"] == "stopped"
    opening.click()
    opening.click()
    expect(sources).not_to_be_checked()

    path = "**/api/sessions/*/export?*"
    held = []
    tab.route(path, lambda route: held.append(route), times=1)
    with tab.expect_request(path):
        structured.click()
    expect(dialog.get_by_label("对话标题")).to_be_disabled()
    expect(dialog.get_by_text("删除对话", exact=True)).to_be_disabled()
    dialog.get_by_text("取消导出", exact=True).click()
    expect(text).to_be_enabled()
    held[0].abort()
    tab.route(path, lambda route: route.fulfill(status=503), times=1)
    text.click()
    expect(dialog.get_by_role("alert")).to_contain_text("导出失败")
    assert len(downloads) == 2
    add("user", "在另一个页面追加的新问题")
    structured.click()
    expect(dialog.get_by_role("alert")).to_contain_text("对话已更新")
    expect(text).to_be_disabled()
    dialog.get_by_text("刷新对话信息").click()
    expect(dialog).to_contain_text("69 条消息")
    opening.click()
    assert len(downloads) == 2
    assert "在另一个页面追加的新问题" in download(text, "txt")
    assert len(downloads) == 3
    tab.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(field).to_have_value("不要导出未发送的草稿")
    assert sum(embed.calls.values()) == before
    print("PASS download TXT/JSON, paged history, opt-in sources, cancellation, revision conflicts, draft, mobile", flush=True)
