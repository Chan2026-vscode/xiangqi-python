"""顶级难度专用联网搜索：只允许访问 Bing 国内版（cn.bing.com）和百度（www.baidu.com）。"""
from __future__ import annotations

import html as _html
import re
import urllib.error
import urllib.parse
import urllib.request

ALLOWED_HOSTS = {"cn.bing.com", "www.baidu.com"}
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


class _AllowlistRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            host = urllib.parse.urlsplit(newurl).hostname or ""
        except Exception:
            host = ""
        if host.lower() not in ALLOWED_HOSTS:
            raise urllib.error.URLError("redirect host blocked: " + host)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_AllowlistRedirect())


def _strip_html(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript).*?>.*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = _html.unescape(raw)
    raw = re.sub(r"\s+", " ", raw)
    return raw.strip()


def _fetch_source(url: str, timeout: float) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise urllib.error.URLError("host not allowed: " + host)
    req = urllib.request.Request(url, headers=_HEADERS)
    with _OPENER.open(req, timeout=timeout) as resp:
        data = resp.read(450_000)
        charset = resp.headers.get_content_charset()
    if not charset:
        charset = "gb18030" if "baidu" in host else "utf-8"
    try:
        text = data.decode(charset, "ignore")
    except Exception:
        text = data.decode("utf-8", "ignore")
    return _strip_html(text)[:2200]


def search_both(query: str, timeout: float = 5.0) -> tuple[str, str]:
    """依次搜索 Bing 国内版和百度；返回 (合并文本, 状态)。任何异常都不抛出。"""
    q = urllib.parse.quote((query or "中国象棋 最佳着法").strip())
    sources = (
        ("Bing国内版", f"https://cn.bing.com/search?q={q}&setlang=zh-CN&cc=CN"),
        ("百度", f"https://www.baidu.com/s?wd={q}"),
    )
    parts: list[str] = []
    statuses: list[str] = []
    for name, url in sources:
        try:
            txt = _fetch_source(url, timeout)
            if txt:
                parts.append(txt)
                statuses.append(name + "✓")
            else:
                statuses.append(name + "空")
        except Exception:
            statuses.append(name + "×")
    return "\n".join(parts), " ".join(statuses)