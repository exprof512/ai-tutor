"""Unit tests for app.services.domain.planner (topic selection and plan drafts)."""
from __future__ import annotations

import hashlib

from app.services.domain.planner import (
    PlanItemDraft,
    PlanTopicInput,
    build_plan_items,
    plan_signature,
    select_plan_topics,
)


def _topic(
    topic_id: int,
    *,
    title: str | None = None,
    mastery: float = 0.5,
    attempts: int = 2,
    order_index: int | None = None,
    has_wrong: bool = False,
    correct: int = 1,
    status: str = "developing",
    recommended_task_id: str | None = None,
) -> PlanTopicInput:
    return PlanTopicInput(
        topic_id=topic_id,
        title=title if title is not None else f"Тема {topic_id}",
        order_index=topic_id if order_index is None else order_index,
        mastery=mastery,
        status=status,
        attempts=attempts,
        correct=correct,
        has_wrong_attempt=has_wrong,
        recommended_task_id=recommended_task_id,
    )


# ---------------------------------------------------------------------------
# select_plan_topics
# ---------------------------------------------------------------------------


def test_select_plan_topics_filters_unattempted_and_orders_weakest_first():
    topics = [
        _topic(1, mastery=0.3, attempts=2, order_index=3),
        _topic(2, mastery=0.3, attempts=1, order_index=1),
        _topic(3, mastery=0.2, attempts=3, order_index=1),
        _topic(4, mastery=0.05, attempts=0, order_index=0),  # never attempted
        _topic(5, mastery=0.10, attempts=0, order_index=0),  # never attempted
    ]
    selected = select_plan_topics(topics)
    assert [t.topic_id for t in selected] == [3, 2, 1]
    # returned objects are the original PlanTopicInput instances
    assert all(isinstance(t, PlanTopicInput) for t in selected)
    # equal mastery: order_index asc, then topic_id asc
    tied = [
        _topic(5, mastery=0.5, order_index=1),
        _topic(2, mastery=0.5, order_index=1),
        _topic(9, mastery=0.5, order_index=0),
    ]
    assert [t.topic_id for t in select_plan_topics(tied)] == [9, 2, 5]


def test_select_plan_topics_respects_max_topics_and_does_not_mutate_input():
    topics = [
        _topic(1, mastery=0.4, order_index=1),
        _topic(2, mastery=0.2, order_index=2),
        _topic(3, mastery=0.3, order_index=3),
    ]
    original = list(topics)
    assert [t.topic_id for t in select_plan_topics(topics, max_topics=2)] == [2, 3]
    assert [t.topic_id for t in select_plan_topics(topics, max_topics=1)] == [2]
    assert select_plan_topics(topics, max_topics=0) == []
    assert select_plan_topics(topics, max_topics=-5) == []
    assert select_plan_topics([], max_topics=5) == []
    assert topics == original


# ---------------------------------------------------------------------------
# build_plan_items: review / gap / practice
# ---------------------------------------------------------------------------


def test_build_plan_items_weak_with_wrong_attempt_gets_review_then_gap():
    topic = _topic(2, title="Уравнения", mastery=0.25, attempts=3, has_wrong=True)
    items = build_plan_items([topic], daily_minutes=45, max_items=8)

    assert len(items) == 2
    review, gap = items
    assert isinstance(review, PlanItemDraft)
    assert review.kind == "review"
    assert review.topic_id == 2
    assert review.title == "Работа над ошибками: Уравнения"
    assert review.description == (
        "Разобрать ошибки в теме «Уравнения»: перечитать разбор "
        "и решить 1–2 похожих задания."
    )
    assert review.priority == 1
    assert review.estimated_minutes == 22  # max(15, 45 // 2)
    assert review.mastery_at_plan == 0.25

    assert gap.kind == "gap"
    assert gap.topic_id == 2
    assert gap.title == "Закрыть пробел: Уравнения"
    assert gap.description == (
        "Повторить теорию по теме «Уравнения» и потренировать 2–3 задания."
    )
    assert gap.priority == 2
    assert gap.estimated_minutes == 45
    assert gap.mastery_at_plan == 0.25


def test_build_plan_items_gap_without_wrong_and_practice_for_mastery_boundary():
    topics = [
        _topic(1, title="Почти сильная", mastery=0.7499, has_wrong=True),
        _topic(2, title="Сильная", mastery=0.75, has_wrong=True),
        _topic(3, title="Слабая", mastery=0.3, has_wrong=False),
    ]
    items = build_plan_items(topics, daily_minutes=45, max_items=8)

    # mastery asc: Слабая (0.3), Почти сильная (0.7499), Сильная (0.75)
    assert [(i.kind, i.topic_id, i.priority) for i in items] == [
        ("gap", 3, 1),
        ("review", 1, 2),
        ("gap", 1, 3),
        ("practice", 2, 4),
    ]
    assert items[0].title == "Закрыть пробел: Слабая"
    assert items[1].title == "Работа над ошибками: Почти сильная"
    assert items[3].title == "Закрепить тему: Сильная"
    assert items[3].description == (
        "Поддерживать навык: решить 2 задания по теме «Сильная»."
    )
    assert items[3].estimated_minutes == 45


def test_build_plan_items_truncates_to_max_items_and_renumbers_priorities():
    topics = [
        _topic(1, title="A", mastery=0.1, has_wrong=True),
        _topic(2, title="B", mastery=0.2, has_wrong=True),
        _topic(3, title="C", mastery=0.3, has_wrong=True),
    ]
    items = build_plan_items(topics, daily_minutes=30, max_items=3)
    assert [(i.kind, i.topic_id, i.priority) for i in items] == [
        ("review", 1, 1),
        ("gap", 1, 2),
        ("review", 2, 3),
    ]
    assert [i.priority for i in items] == [1, 2, 3]
    assert [i.estimated_minutes for i in items] == [15, 30, 15]  # review=30//2, gap=30
    assert all(i.topic_id != 3 for i in items)  # later topics are cut off

    # daily_minutes is clamped to at least 15; review = max(15, daily // 2)
    for daily, expected_review, expected_gap in [
        (0, 15, 15),
        (10, 15, 15),
        (15, 15, 15),
        (45, 22, 45),
        (60, 30, 60),
    ]:
        review, gap = build_plan_items(
            [_topic(1, mastery=0.2, has_wrong=True)], daily_minutes=daily, max_items=8
        )
        assert review.kind == "review" and gap.kind == "gap"
        assert review.estimated_minutes == expected_review, daily
        assert gap.estimated_minutes == expected_gap, daily


def test_build_plan_items_zero_items_unattempted_topics_and_topic_cap():
    topics = [_topic(1, mastery=0.1, has_wrong=True)]
    assert build_plan_items(topics, daily_minutes=45, max_items=0) == []
    assert build_plan_items(topics, daily_minutes=45, max_items=-2) == []
    assert build_plan_items([], daily_minutes=45, max_items=8) == []
    # unattempted topics never produce items, even with has_wrong_attempt=True
    unattempted = [_topic(1, mastery=0.1, attempts=0, has_wrong=True)]
    assert build_plan_items(unattempted, daily_minutes=45, max_items=8) == []
    # max_items is also the cap on the number of selected topics
    strong_topics = [
        _topic(i, title=f"Тема {i}", mastery=0.8 + i * 0.01, attempts=3, has_wrong=False)
        for i in range(1, 8)
    ]
    assert len(build_plan_items(strong_topics, daily_minutes=45, max_items=8)) == 7
    assert len(build_plan_items(strong_topics, daily_minutes=45, max_items=5)) == 5
    assert len(build_plan_items(strong_topics, daily_minutes=45, max_items=1)) == 1


def test_build_plan_items_rounds_mastery_at_plan_and_skips_unattempted():
    topics = [
        _topic(1, title="Слабая", mastery=0.256, attempts=2, has_wrong=False),
        _topic(2, title="Новичок", mastery=0.0, attempts=0, has_wrong=True),
    ]
    items = build_plan_items(topics, daily_minutes=45, max_items=8)
    assert len(items) == 1
    assert items[0].kind == "gap"
    assert items[0].topic_id == 1
    assert items[0].mastery_at_plan == 0.26


# ---------------------------------------------------------------------------
# plan_signature
# ---------------------------------------------------------------------------


def test_plan_signature_is_sha256_of_ordered_pairs():
    expected = hashlib.sha256("review:2|gap:2".encode("utf-8")).hexdigest()
    signature = plan_signature([("review", 2), ("gap", 2)])
    assert signature == expected
    assert len(signature) == 64
    assert signature == plan_signature([("review", 2), ("gap", 2)])  # deterministic
    assert signature != plan_signature([("gap", 2), ("review", 2)])  # order matters
    assert plan_signature([]) == hashlib.sha256(b"").hexdigest()
    # signature of generated items matches the (kind, topic_id) pairs; drafts accepted
    topic = _topic(2, title="Уравнения", mastery=0.25, attempts=3, has_wrong=True)
    items = build_plan_items([topic], daily_minutes=45, max_items=8)
    pairs = [(item.kind, item.topic_id) for item in items]
    assert plan_signature(pairs) == plan_signature(items)
    assert plan_signature(items) == hashlib.sha256("review:2|gap:2".encode("utf-8")).hexdigest()
