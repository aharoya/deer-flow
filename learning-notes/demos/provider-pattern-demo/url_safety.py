"""共享的 URL 安全筛查（对应 community/url_safety.py 的简化版）。

纯字符串检查、不做 DNS；真正下载时下载器还会在连接时再校验地址。
"""

from __future__ import annotations

from urllib.parse import urlsplit


def safe_public_result_url(url: str) -> str | None:
    """允许公开 http(s) 结果 URL，拒绝内嵌凭证 / 空白 / 私有主机；返回原 URL 或 None。"""
    if not isinstance(url, str) or not url or any(ch.isspace() for ch in url):
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    host = parsed.hostname.lower()
    blocked = (
        host == "localhost"
        or host.endswith(".localhost")
        or host == "127.0.0.1"
        or host == "::1"
        or host.startswith("10.")
        or host.startswith("192.168.")
        or host.startswith("169.254.")
        or host == "0.0.0.0"
    )
    return None if blocked else url
