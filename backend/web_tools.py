"""联网搜索与网页正文读取工具（阶段 5：多工具 Agent 能力 + SSRF 安全防护）。

核心职责：
1. validate_public_url：严格校验目标 URL，防止 SSRF（服务端请求伪造）探测内网或云主机元数据
2. web_search：调用免费免 Key 的 DuckDuckGo (ddgs) 搜索引擎获取实时网页摘要
3. fetch_webpage：安全跟踪重定向抓取网页 HTML，清洗导航/脚本后提取纯净正文
"""

import asyncio
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from ddgs import DDGS
import httpx

DEFAULT_TIMEOUT = 12.0
MAX_REDIRECTS = 3
MAX_HTML_BYTES = 1 * 1024 * 1024  # 单页最多读取 1 MB 原始响应，防止大文件打爆内存
MAX_TEXT_CHARS = 5000  # 传给大模型的单页正文上限
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
}


def _is_public_ip(ip_str: str) -> bool:
    """仅放行真正的公网 IP，拦下回环、私网、云元数据（169.254.169.254）与保留地址。"""
    ip_obj = ipaddress.ip_address(ip_str)
    return (
        ip_obj.is_global
        and not ip_obj.is_private
        and not ip_obj.is_loopback
        and not ip_obj.is_link_local
        and not ip_obj.is_multicast
        and not ip_obj.is_reserved
        and not ip_obj.is_unspecified
    )


def validate_public_url(url: str) -> str:
    """校验 URL 合法性并验证解析出的全部 IP 均为公网地址，防 SSRF 攻击。"""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("仅支持 http 或 https 网页链接")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("无效的网址：缺少域名")

    if (
        hostname in BLOCKED_HOSTNAMES
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise ValueError("安全策略拦截：禁止访问本机或内网域名")

    # 如果本身就是 IP 字面量，先直接校验
    try:
        if not _is_public_ip(hostname):
            raise ValueError("安全策略拦截：禁止访问内网、回环或保留 IP 地址")
        return cleaned
    except ValueError as exc:
        if "安全策略拦截" in str(exc):
            raise
        # 非纯 IP，继续按域名执行 DNS 解析校验

    try:
        addr_infos = socket.getaddrinfo(hostname, parsed.port or 80, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"无法解析域名 {hostname}: {exc}")

    if not addr_infos:
        raise ValueError(f"域名 {hostname} 未解析到有效地址")

    for info in addr_infos:
        ip_str = info[4][0]
        if not _is_public_ip(ip_str):
            raise ValueError("安全策略拦截：目标域名指向内网或保留 IP 地址")

    return cleaned


def _sync_ddgs_search(query: str, max_results: int) -> list[dict]:
    """同步执行 DuckDuckGo 搜索，供 asyncio.to_thread 在工作线程中调用。"""
    with DDGS() as ddgs:
        raw_results = list(ddgs.text(query, max_results=max_results) or [])

    items: list[dict] = []
    for item in raw_results:
        title = str(item.get("title") or "").strip()
        url = str(item.get("href") or item.get("url") or "").strip()
        snippet = str(item.get("body") or item.get("snippet") or "").strip()
        if not url:
            continue
        items.append(
            {
                "type": "web",
                "title": title or url,
                "url": url,
                "content": snippet,
            }
        )
    return items


async def web_search(query: str, max_results: int = 5) -> list[dict]:
    """异步联网搜索：在线程池运行 ddgs，不阻塞 FastAPI 事件循环。"""
    clean_query = query.strip()
    if not clean_query:
        raise ValueError("搜索关键词不能为空")

    safe_limit = max(1, min(8, int(max_results or 5)))
    return await asyncio.to_thread(_sync_ddgs_search, clean_query, safe_limit)


def extract_clean_text_from_html(html: str, max_chars: int = MAX_TEXT_CHARS) -> tuple[str, str]:
    """从原始 HTML 中剔除脚本、样式与导航噪声，提取网页标题和干净正文。"""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""

    for tag in soup(["script", "style", "noscript", "iframe", "svg", "nav", "footer", "header"]):
        tag.decompose()

    # 优先提取 <main> 或 <article> 主体区域，抓不到再退回整页文本
    main_container = soup.find("article") or soup.find("main") or soup.body or soup
    raw_text = main_container.get_text(separator="\n")

    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "\n...(正文过长已截断)"

    return title, text


async def fetch_webpage(url: str, max_chars: int = MAX_TEXT_CHARS) -> dict:
    """抓取指定公网网页正文：逐跳校验重定向防止 SSRF 绕过。"""
    current_url = await asyncio.to_thread(validate_public_url, url)

    async with httpx.AsyncClient(
        timeout=DEFAULT_TIMEOUT,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        response = None
        for _ in range(MAX_REDIRECTS + 1):
            response = await client.get(current_url)
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    break
                next_url = urljoin(current_url, location)
                current_url = await asyncio.to_thread(validate_public_url, next_url)
                continue
            break

        if response is None:
            raise RuntimeError("未能获取到网页响应")
        if response.is_redirect:
            raise ValueError("网页重定向次数过多")
        if response.status_code >= 400:
            raise RuntimeError(f"网页访问失败（HTTP {response.status_code}）")

        content_type = response.headers.get("content-type", "").lower()
        if not any(
            allowed in content_type
            for allowed in ("text/html", "text/plain", "application/json", "application/xml", "text/markdown")
        ):
            raise ValueError(f"不支持读取非文本类型内容：{content_type or 'unknown'}")

        raw_bytes = response.content[:MAX_HTML_BYTES]
        encoding = response.encoding or "utf-8"
        decoded = raw_bytes.decode(encoding, errors="replace")

    if "text/html" in content_type:
        title, text = extract_clean_text_from_html(decoded, max_chars=max_chars)
    else:
        title = current_url
        text = decoded.strip()[:max_chars]

    if not text:
        raise ValueError("该网页未提取到有效正文（可能是纯前端动态渲染页面）")

    return {
        "type": "web",
        "title": title or current_url,
        "url": current_url,
        "content": text,
    }
