"""判定 HTTP 抓取结果是否需要升级到浏览器渲染。"""

from __future__ import annotations

import re
from typing import Literal

from bs4 import BeautifulSoup

Verdict = Literal["ok", "js_required", "blocked", "challenge", "not_found", "error"]

_CHALLENGE_TITLES = (
    "just a moment",
    "attention required",
    "请稍候",
    "安全验证",
    "访问验证",
    "please wait",
    "checking your browser",
    "ddos-guard",
    "verifying you are human",
)
_ANTI_BOT_MARKERS = (
    "__cf_chl",
    "cf-browser-verification",
    "challenge-platform",
    "_incapsula_resource",
    "incap_ses",
    "aliyun_waf",
    "acw_sc__v2",
    "_waf_bd8ce2ce37",
    "geetest",
    "perimeterx",
    "px-captcha",
    "datadome",
    "tencent waf",
    "zh-zse-ck",
    "zse-ck",
)
_ANTI_BOT_HEADERS = ("cf-mitigated", "x-datadome", "x-px", "x-amzn-waf-action")
_CF_CHALLENGE_MARKUP = re.compile(
    r'''<(?:div|form|script)\b[^>]*\s(?:id\s*=\s*["'](?:cf-browser-verification|challenge-platform)["']'''
    r'''|src\s*=\s*["'][^"']*/cdn-cgi/challenge-platform/)''', re.I
)
_CAPTCHA_WIDGET = re.compile(
    r'''<(?:div|form|iframe|input)\b[^>]*\s(?:class|id|name)\s*=\s*["']?[^>]*?'''
    r'''\b(?:g-recaptcha|h-captcha|cf-turnstile|geetest_[\w-]+|captcha)\b[^>]*>''', re.I
)
_CAPTCHA_HEADING = re.compile(
    r"<h1\b[^>]*>\s*(?:please\s+)?(?:verify (?:that )?you are human|complete the captcha|"
    r"human verification|人机验证|安全验证|访问验证|请(?:先)?完成验证)(?=[\s.!。！<])", re.I
)
_SPA_ROOT = re.compile(
    r'<div[^>]+id=["\'](app|root|__next|__nuxt|main-app)["\'][^>]*>\s*</div>', re.I
)


def is_challenge_page(title: str, html: str) -> bool:
    title_prefix = re.split(r"\s*[|｜]\s*|\s+[-–—]\s+", title, maxsplit=1)[0]
    title_prefix = title_prefix.strip().lower().rstrip(".!…。！ ")
    return title_prefix in _CHALLENGE_TITLES or bool(_CF_CHALLENGE_MARKUP.search(html[:50000]))


def is_challenge(status: int, headers: dict[str, str], html: str, content_type: str = "text/html") -> bool:
    """判断页面是否为人机验证 / 反爬质询页。"""
    lower_headers = {k.lower(): v for k, v in headers.items()}
    if lower_headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime and "html" not in mime:
        return False
    title_match = re.search(r"<title[^>]*>(.*?)</title>", html[:20000], re.I | re.S)
    if is_challenge_page(title_match.group(1) if title_match else "", html):
        return True
    head = html[:50000]
    if status >= 400 and any(marker in head.lower() for marker in _ANTI_BOT_MARKERS):
        return True
    return bool(_CAPTCHA_WIDGET.search(head) and (status >= 400 or _CAPTCHA_HEADING.search(head)))


def visible_text_length(html: str) -> tuple[int, int]:
    """返回 (可见文本字符数, script 标签数)。"""
    soup = BeautifulSoup(html, "lxml")
    scripts = len(soup.find_all("script"))
    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    return len(re.sub(r"\s+", "", text)), scripts


def detect(status: int, headers: dict[str, str], html: str, content_type: str = "text/html") -> Verdict:
    lower_headers = {k.lower(): v for k, v in headers.items()}
    head = html[:50000].lower()

    if status == 404 or status == 410:
        return "not_found"
    if is_challenge(status, headers, html, content_type):
        return "challenge"
    if any(h in lower_headers for h in _ANTI_BOT_HEADERS):
        return "blocked"
    if status in (401, 403, 405, 429, 503, 520, 521, 522, 523, 525, 526, 412, 418):
        return "blocked"
    if status >= 400:
        return "error"

    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime and "html" not in mime:
        return "ok"

    text_len, scripts = visible_text_length(html)
    if _SPA_ROOT.search(html) and text_len < 500:
        return "js_required"
    if text_len < 200 and scripts >= 3:
        return "js_required"
    if "<noscript" in head and ("enable javascript" in head or "启用 javascript" in head or "开启javascript" in head) and text_len < 800:
        return "js_required"
    return "ok"
