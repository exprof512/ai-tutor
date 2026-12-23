"""Individual study plan construction (pure functions).

No ORM, no database, no network: the caller maps ``PlanItemDraft`` objects
onto its own persistence layer.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from math import isfinite
from typing import Any, Sequence

__all__ = [
    "PlanTopicInput",
    "PlanItemDraft",
    "select_plan_topics",
    "build_plan_items",
    "plan_signature",
]

_MASTERY_STRONG = 0.75


@dataclass(frozen=True)
class PlanTopicInput:
    """Topic state used to prioritise and draft study-plan items."""

    topic_id: int
    title: str
    order_index: int
    mastery: float
    status: str
    attempts: int
    correct: int
    has_wrong_attempt: bool
    recommended_task_id: str | None


@dataclass(frozen=True)
class PlanItemDraft:
    """One generated plan item (before persistence assigns ids/dates)."""

    kind: str
    topic_id: int
    title: str
    description: str
    priority: int
    estimated_minutes: int
    mastery_at_plan: float


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _mastery_of(topic: PlanTopicInput) -> float:
    try:
        value = float(topic.mastery)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not isfinite(value):
        return 0.0
    return value


def select_plan_topics(
    topics: Sequence[PlanTopicInput],
    *,
    max_topics: int = 5,
) -> list[PlanTopicInput]:
    """Select topics that have at least one attempt, weakest first.

    Ordering: (mastery asc, order_index asc, topic_id asc).  At most
    ``max_topics`` topics are returned; ``max_topics <= 0`` yields [].
    """
    limit = _as_int(max_topics, 0)
    if limit <= 0:
        return []
    eligible = [topic for topic in (topics or ()) if _as_int(topic.attempts, 0) > 0]
    eligible.sort(
        key=lambda topic: (
            _mastery_of(topic),
            _as_int(topic.order_index, 0),
            _as_int(topic.topic_id, 0),
        )
    )
    return eligible[:limit]


def build_plan_items(
    topics: Sequence[PlanTopicInput],
    *,
    daily_minutes: int,
    max_items: int = 8,
) -> list[PlanItemDraft]:
    """Draft plan items for the weakest attempted topics.

    Topics are taken from ``select_plan_topics(topics, max_topics=max_items)``
    (i.e. the same cap as the total number of items).  For each topic:

    * ``review`` ("Работа над ошибками") — when there was a wrong attempt and
      mastery < 0.75; estimated minutes = max(15, daily_minutes // 2);
    * then ``gap`` ("Закрыть пробел") when mastery < 0.75, otherwise
      ``practice`` ("Закрепить тему"); estimated minutes = daily_minutes.

    Items keep that order (review before gap/practice), are truncated to
    ``max_items`` and numbered with ``priority`` 1..N.  ``max_items <= 0``
    yields [].  ``daily_minutes`` is clamped to at least 15.
    """
    limit = _as_int(max_items, 0)
    if limit <= 0:
        return []

    minutes = _as_int(daily_minutes, 45)
    if minutes < 15:
        minutes = 15
    review_minutes = max(15, minutes // 2)

    selected = select_plan_topics(topics, max_topics=limit)

    entries: list[tuple[str, int, str, str, int, float]] = []
    for topic in selected:
        mastery = _mastery_of(topic)
        topic_id = topic.topic_id
        title = topic.title
        mastery_at_plan = round(mastery, 2)

        if topic.has_wrong_attempt and mastery < _MASTERY_STRONG:
            entries.append(
                (
                    "review",
                    topic_id,
                    f"Работа над ошибками: {title}",
                    (
                        f"Разобрать ошибки в теме «{title}»: перечитать разбор "
                        "и решить 1–2 похожих задания."
                    ),
                    review_minutes,
                    mastery_at_plan,
                )
            )

        if mastery < _MASTERY_STRONG:
            entries.append(
                (
                    "gap",
                    topic_id,
                    f"Закрыть пробел: {title}",
                    (
                        f"Повторить теорию по теме «{title}» и потренировать "
                        "2–3 задания."
                    ),
                    minutes,
                    mastery_at_plan,
                )
            )
        else:
            entries.append(
                (
                    "practice",
                    topic_id,
                    f"Закрепить тему: {title}",
                    f"Поддерживать навык: решить 2 задания по теме «{title}».",
                    minutes,
                    mastery_at_plan,
                )
            )

    drafts: list[PlanItemDraft] = []
    for index, (kind, topic_id, title, description, estimated, mastery_at_plan) in enumerate(
        entries[:limit], start=1
    ):
        drafts.append(
            PlanItemDraft(
                kind=kind,
                topic_id=topic_id,
                title=title,
                description=description,
                priority=index,
                estimated_minutes=estimated,
                mastery_at_plan=mastery_at_plan,
            )
        )
    return drafts


def plan_signature(items: Sequence[tuple[str, int]]) -> str:
    """Stable content hash of an ordered list of ``(kind, topic_id)`` pairs.

    sha256 hex of ``"|".join(f"{kind}:{topic_id}" ...)``.  Order matters.
    For convenience, ``PlanItemDraft`` instances are accepted too.
    """
    parts: list[str] = []
    for item in items or ():
        if isinstance(item, (tuple, list)):
            if len(item) >= 2:
                kind, topic_id = item[0], item[1]
            else:
                kind, topic_id = "", ""
        else:
            kind = getattr(item, "kind", "")
            topic_id = getattr(item, "topic_id", "")
        parts.append(f"{kind}:{topic_id}")
    payload = "|".join(parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
