"""凭证解析与脱敏（对应 community/provider_credentials.py 的简化版）。"""

from __future__ import annotations

import os


def resolve_api_key(configured: str | None, env_name: str) -> str | None:
    """配置值优先，否则回退环境变量；空串视为未配置。"""
    if isinstance(configured, str) and configured.strip():
        return configured.strip()
    value = os.getenv(env_name)
    return value.strip() if value and value.strip() else None


def redact_secret(text: str, secret: str | None) -> str:
    """错误/日志文本中抹掉密钥原值（脱敏）。"""
    if not secret or not isinstance(text, str):
        return text
    return text.replace(secret, "***")
