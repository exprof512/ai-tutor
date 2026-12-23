"""RAG health для /readyz (Qdrant доступен + эмбеддер настроен)."""

from __future__ import annotations

import logging
from typing import Any

from app.services.rag.config import RagSettings, get_rag_settings
from app.services.rag.store import store_from_settings

logger = logging.getLogger("app.rag.health")


async def rag_health_status(settings: RagSettings | None = None) -> bool | None:
    """True — Qdrant отвечает; False — не отвечает; None — выключен/не настроен.

    Никогда не бросает. Для local mode создаёт/открывает клиент (может
    создать пустой каталог .qdrant_local) и закрывает его.
    """
    settings = settings or get_rag_settings()
    store = None
    try:
        store = store_from_settings(settings)
        return await store.health()
    except Exception as exc:  # noqa: BLE001
        logger.warning("RAG health failed: %s", type(exc).__name__)
        return False
    finally:
        if store is not None:
            try:
                await store.close()
            except Exception:  # noqa: BLE001
                pass


__all__ = ["rag_health_status"]
