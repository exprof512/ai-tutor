"""Настройки RAG: env + app.core.config.Settings (fallback на env/defaults)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[3]

# Дефолтная коллекция Qdrant (переопределяется QDRANT_COLLECTION / Settings).
DEFAULT_COLLECTION = "exam_tutor_knowledge"
# fastembed 0.10.0 не поддерживает intfloat/multilingual-e5-small.
# Реально поддерживаемая multilingual ONNX-модель (384 dim, ~0.22 GB):
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

ALLOWED_SOURCE_DOMAINS: tuple[str, ...] = (
    "fipi.ru",
    "doc.fipi.ru",
    "oge.fipi.ru",
    "ege.fipi.ru",
    "obrnadzor.gov.ru",
)


def _core_settings() -> Any | None:
    try:
        from app.core.config import get_settings  # type: ignore

        return get_settings()
    except Exception:
        return None


def _from_core_or_env(name: str, env_name: str, default: Any, cast: type = str) -> Any:
    settings = _core_settings()
    if settings is not None and hasattr(settings, name):
        value = getattr(settings, name)
        if value is not None:
            return cast(value)
    raw = os.environ.get(env_name)
    if raw is None or raw == "":
        return default
    if cast is bool:
        return str(raw).strip().lower() in {"1", "true", "yes", "on"}
    return cast(raw)


@dataclass(frozen=True, slots=True)
class RagSettings:
    qdrant_url: str
    qdrant_path: str
    qdrant_api_key: str
    collection: str
    embedding_provider: str
    embedding_model: str
    embedding_dimension: int
    embedding_cache_dir: str
    embedding_model_path: str
    embedding_batch_size: int
    rag_top_k: int
    score_threshold: float
    max_context_chars: int
    ingest_batch_size: int
    allowed_domains: tuple[str, ...]

    @property
    def uses_remote_qdrant(self) -> bool:
        return bool(self.qdrant_url.strip())


def _resolve_path(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return str((BACKEND_DIR / ".qdrant_local").resolve())
    if raw == ":memory:":
        return raw
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = BACKEND_DIR / path
    return str(path.resolve())


def _load() -> RagSettings:
    qdrant_url = str(_from_core_or_env("qdrant_url", "QDRANT_URL", "")).strip()
    qdrant_path = _resolve_path(
        str(_from_core_or_env("qdrant_path", "QDRANT_PATH", ".qdrant_local"))
    )
    qdrant_api_key = str(_from_core_or_env("qdrant_api_key", "QDRANT_API_KEY", ""))
    collection = str(
        _from_core_or_env("qdrant_collection", "QDRANT_COLLECTION", DEFAULT_COLLECTION)
    ).strip() or DEFAULT_COLLECTION
    provider = str(
        _from_core_or_env("embedding_provider", "EMBEDDING_PROVIDER", "fastembed")
    ).strip().lower() or "fastembed"
    model = str(
        _from_core_or_env("embedding_model", "EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
    ).strip() or DEFAULT_EMBEDDING_MODEL
    # EMBEDDING_DIM — для hash-эмбеддера; для fastembed размер берётся из модели.
    env_dim = os.environ.get("EMBEDDING_DIM")
    if env_dim:
        dimension = int(env_dim)
    else:
        dimension = int(
            _from_core_or_env("embedding_dimension", "EMBEDDING_DIM", 384, int)
        )
    raw_cache_dir = str(
        os.environ.get("EMBEDDING_CACHE_DIR")
        or getattr(_core_settings(), "embedding_cache_dir", "")
        or ""
    ).strip()
    cache_dir = _resolve_path(raw_cache_dir) if raw_cache_dir else ""
    # Локально скачанная модель (specific_model_path) — если задана или лежит
    # в backend/.models/<имя-модели>; иначе fastembed скачает её в cache_dir.
    raw_model_path = str(
        os.environ.get("EMBEDDING_MODEL_PATH")
        or getattr(_core_settings(), "embedding_model_path", "")
        or ""
    ).strip()
    if raw_model_path:
        embedding_model_path = _resolve_path(raw_model_path)
    else:
        auto_model_dir = BACKEND_DIR / ".models" / model.split("/")[-1]
        # Авто-локальная модель используется, только если каталог полный
        # (есть ONNX-файл), иначе fastembed возьмёт cache_dir/скачает модель.
        has_onnx = auto_model_dir.is_dir() and any(auto_model_dir.glob("*.onnx"))
        embedding_model_path = str(auto_model_dir) if has_onnx else ""
    embedding_batch_size = int(
        os.environ.get("EMBEDDING_BATCH_SIZE")
        or getattr(_core_settings(), "embedding_batch_size", 0)
        or 32
    )
    return RagSettings(
        qdrant_url=qdrant_url,
        qdrant_path=qdrant_path,
        qdrant_api_key=qdrant_api_key,
        collection=collection,
        embedding_provider=provider,
        embedding_model=model,
        embedding_dimension=max(8, dimension),
        embedding_cache_dir=cache_dir,
        embedding_model_path=embedding_model_path,
        embedding_batch_size=max(1, embedding_batch_size),
        rag_top_k=max(1, int(_from_core_or_env("rag_top_k", "RAG_TOP_K", 4, int))),
        score_threshold=min(
            1.0,
            max(
                0.0,
                float(
                    _from_core_or_env(
                        "rag_score_threshold", "RAG_SCORE_THRESHOLD", 0.35, float
                    )
                ),
            ),
        ),
        max_context_chars=max(
            500,
            int(os.environ.get("RAG_MAX_CONTEXT_CHARS") or 6000),
        ),
        ingest_batch_size=max(
            1, int(os.environ.get("RAG_INGEST_BATCH_SIZE") or 32)
        ),
        allowed_domains=ALLOWED_SOURCE_DOMAINS,
    )


@lru_cache(maxsize=1)
def get_rag_settings() -> RagSettings:
    return _load()


def reset_rag_settings_cache() -> None:
    get_rag_settings.cache_clear()


__all__ = [
    "ALLOWED_SOURCE_DOMAINS",
    "BACKEND_DIR",
    "DEFAULT_COLLECTION",
    "DEFAULT_EMBEDDING_MODEL",
    "RagSettings",
    "get_rag_settings",
    "reset_rag_settings_cache",
]
