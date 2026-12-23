"""Allowlist официальных доменов-источников.

Ссылки в ответах/источниках строятся ТОЛЬКО из метаданных RAG, прошедших
эту проверку: https, без userinfo/нестандартных портов, хост — точный домен
или поддомен из allowlist. URL, придуманный моделью, в sources не попадает
никогда (sources формирует сервер).
"""

from __future__ import annotations

from urllib.parse import urlsplit

from app.services.rag.config import ALLOWED_SOURCE_DOMAINS

ALLOWED_DOMAINS: tuple[str, ...] = ALLOWED_SOURCE_DOMAINS


def is_allowed_source_url(url: object, *, allowed_domains: tuple[str, ...] = ALLOWED_DOMAINS) -> bool:
    if not isinstance(url, str):
        return False
    url = url.strip()
    if not url or len(url) > 2048:
        return False
    if any(ord(ch) < 32 or ch.isspace() for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() != "https":
        return False
    if parts.username or parts.password:
        return False
    if parts.port not in (None, 443):
        return False
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    for domain in allowed_domains:
        domain = domain.lower().rstrip(".")
        if host == domain or host.endswith("." + domain):
            return True
    return False


def safe_source_url(url: object) -> str | None:
    """Нормализованный URL или None, если он не прошёл allowlist."""
    if not is_allowed_source_url(url):
        return None
    return str(url).strip()


__all__ = ["ALLOWED_DOMAINS", "is_allowed_source_url", "safe_source_url"]
