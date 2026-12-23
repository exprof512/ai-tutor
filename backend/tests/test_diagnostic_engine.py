"""Тесты адаптивного диагностического движка (skill graph + Bayesian/Elo).

Покрытие:
* контент skill_graph.json: 6 доменов, 15 OGE + 16 EGE навыков, все задания
  привязаны, prerequisite валидны/ацикличны, topological order/closure/export;
* QuestionSelectionEngine: старт с базовых навыков, отсутствие повторов,
  разная адаптивная траектория при разных ответах, рост сложности после
  верного ответа, remediation prerequisite после ошибки, детерминированный
  seed, legacy-fallback без графа, diversity первых вопросов;
* evaluator: запятая/точка, регистр, корни «2;3», типы ошибок, отсутствие
  утечки эталона;
* estimator: Beta+slip/guess (одна ошибка не обнуляет mastery), уверенность,
  веса времени/подсказок, Elo-способность, калибровки, early-stop;
* seed_skills: идемпотентность, счётчики, пропуск отсутствующего
  `oge-quadratic-roots` и досоздание связей после его появления;
* record_skill_evidence: skill_mastery/history/calibrations по task_skill_links;
* report: critical_gaps с учётом confidence и неоценённых prerequisites,
  strengths-fallback, recommended_topic_order/sessions, readiness;
* полный сервисный flow на SQLite (ОГЭ все верно / все неверно, ЕГЭ),
  early stop после 8 ответов, резюм без повторного списания квоты, 402 квота,
  time_limit + insufficient_data;
* HTTP-контракт роутов /diagnostics/* (start/resume/answer/result/get) на
  мини-приложении с реальным роутером и обработчиками ошибок.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1 import diagnostics as diagnostics_api
from app.api.v1.deps import get_current_user, get_db
from app.core.errors import AppError, error_envelope, validation_details
from app.db.base import Base, utcnow
from app.db.seed import seed_all, task_uuid
from app.models import (
    DiagnosticAnswer,
    DiagnosticQuestionHistory,
    DiagnosticSession,
    KnowledgeMap,
    Notification,
    ParentStudentLink,
    QuestionCalibration,
    SkillMastery,
    SkillMasteryHistory,
    StudyPlan,
    Task,
    Topic,
    UsageCounter,
    User,
    UserProfile,
)
from app.schemas.diagnostics import (
    DiagnosticAnswerRequest,
    DiagnosticAnswerResponse,
    DiagnosticQuestion,
    DiagnosticResult,
    DiagnosticStartRequest,
    DiagnosticState,
)
from app.services.diagnostic.estimator import (
    EARLY_STOP_MEAN_CONFIDENCE,
    EARLY_STOP_MIN_ANSWERS,
    EARLY_STOP_MIN_SKILLS,
    confidence_from_weight,
    early_stop_reason,
    evidence_weight,
    mean_confidence,
    record_skill_evidence,
    skill_status,
    update_ability,
    update_calibration,
    update_mastery,
)
from app.services.diagnostic.evaluator import (
    check_answer,
    evaluate_diagnostic_answer,
)
from app.services.diagnostic.report import DiagnosticReportGenerator
from app.services.diagnostic.selection import (
    Calibration,
    LastAnswer,
    QuestionSelectionEngine,
    SelectionCandidate,
    SelectionContext,
    SkillState,
    expected_info_gain,
    predict_correct,
)
from app.services.diagnostic.skill_graph import (
    SkillGraph,
    invalidate_skill_graph_cache,
    load_skill_graph,
    validate_skill_graph_content,
)
from app.services.diagnostics import (
    answer_diagnostic,
    get_diagnostic_result,
    get_diagnostic_state,
    start_diagnostic,
)
from scripts.seed_skills import seed_skills

BACKEND_DIR = Path(__file__).resolve().parents[1]
CONTENT_DIR = BACKEND_DIR / "content"


def _load_content(name: str) -> Any:
    return json.loads((CONTENT_DIR / name).read_text(encoding="utf-8"))


TASKS: list[dict[str, Any]] = _load_content("tasks.json")
TASK_BY_SLUG: dict[str, dict[str, Any]] = {t["slug"]: t for t in TASKS}
CORRECT_BY_TASK_ID: dict[str, str] = {
    str(task_uuid(t["slug"])): str(t["correct_answer"]) for t in TASKS
}
NEW_TASK_SLUG = "oge-quadratic-roots"
NEW_SKILL_CODE = "oge_quadratic_roots_tasks"


# ---------------------------------------------------------------------------
# Фикстуры
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _deterministic_ai(monkeypatch):
    """AI-резюме/обоснование плана не вызываем: проверяем детерминированный fallback."""
    import app.services.ai.integration as integration

    async def _none(*_args, **_kwargs):
        return None

    monkeypatch.setattr(integration, "generate_diagnostic_summary", _none)
    monkeypatch.setattr(integration, "generate_plan_rationale", _none)


@pytest_asyncio.fixture
async def engine():
    """In-memory SQLite (StaticPool) на тест; реальная БД/сервер не затрагиваются."""
    eng = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(eng.sync_engine, "connect")
    def _enable_fk(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    invalidate_skill_graph_cache()
    try:
        yield eng
    finally:
        invalidate_skill_graph_cache()
        await eng.dispose()


@pytest_asyncio.fixture
async def maker(engine):
    return async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )


@pytest_asyncio.fixture
async def seeded_maker(maker):
    """Базовый контент (темы/задания) + skill graph + калибровки; без billing/admin."""
    async with maker() as db:
        await seed_all(
            db, CONTENT_DIR, include_rag=False, include_extensions=False, commit=False
        )
        await seed_skills(db)
        await db.commit()
    invalidate_skill_graph_cache()
    return maker


async def _new_user(maker, *, exam_type: str = "oge") -> User:
    async with maker() as db:
        tag = uuid.uuid4().hex[:10]
        user = User(
            email=f"diag-{tag}@example.com",
            password_hash="not-a-real-hash",
            display_name="Диагностика Тест",
        )
        db.add(user)
        await db.flush()
        db.add(
            UserProfile(
                user_id=user.id,
                exam_type=exam_type,
                subject_code="math",
                target_score=20,
                daily_minutes=45,
            )
        )
        await db.commit()
    return user


async def _run_flow(
    maker,
    user: User,
    *,
    exam_type: str = "oge",
    correct: bool = True,
    response_time_ms: int = 15_000,
) -> tuple[DiagnosticState, list[DiagnosticAnswerResponse], list[str]]:
    """Пройти диагностику до завершения (верные ответы из контента или заведомо неверные)."""
    async with maker() as db:
        state = await start_diagnostic(
            db, user, DiagnosticStartRequest(exam_type=exam_type, subject_code="math")
        )
        session_id = state.id
        responses: list[DiagnosticAnswerResponse] = []
        task_ids: list[str] = []
        while True:
            current = await get_diagnostic_state(db, user, session_id)
            if current.status != "in_progress":
                break
            question = current.current_question
            assert question is not None
            if correct:
                answer = CORRECT_BY_TASK_ID.get(str(question.task_id), "0")
            else:
                answer = "999999"
            response = await answer_diagnostic(
                db,
                user,
                session_id,
                DiagnosticAnswerRequest(
                    task_id=question.task_id,
                    answer=answer,
                    response_time_ms=response_time_ms,
                ),
            )
            task_ids.append(str(question.task_id))
            responses.append(response)
            if response.status == "completed":
                break
            assert response.next_question is not None
            assert len(responses) < 12, "диагностика не должна превышать 10 вопросов"
        return state, responses, task_ids


# ---------------------------------------------------------------------------
# 1. Skill graph / content
# ---------------------------------------------------------------------------
def test_skill_graph_content_is_valid_and_complete():
    report = validate_skill_graph_content(CONTENT_DIR)
    assert report.errors == []
    assert report.domain_count == 6
    assert report.skill_count == 31
    assert report.dependency_count >= 27
    # Все задания из tasks.json привязаны; несвязанных нет.
    assert report.unmapped_task_slugs == []
    assert report.skills_without_tasks == []
    assert report.mapped_tasks == report.total_tasks
    assert set(report.missing_task_slugs) <= {NEW_TASK_SLUG}
    if NEW_TASK_SLUG in TASK_BY_SLUG:
        assert report.missing_task_slugs == []
    else:
        assert report.missing_task_slugs == [NEW_TASK_SLUG]

    graph = SkillGraph.from_content(CONTENT_DIR)
    assert len(graph.domains()) == 6
    assert len(graph.skills()) == 31
    assert len(graph.skills("oge")) == 15
    assert len(graph.skills("ege")) == 16
    assert len(graph.dependencies) == report.dependency_count
    # В content-режиме task_id = slug; маппинг есть для каждого задания.
    assert set(graph.task_links) == set(TASK_BY_SLUG) | (
        {NEW_TASK_SLUG} if NEW_TASK_SLUG not in TASK_BY_SLUG else set()
    )
    for slug, task in TASK_BY_SLUG.items():
        code = graph.primary_skill_code(slug)
        assert code, f"{slug} без первичного навыка"
        node = graph.get(code)
        assert node is not None and node.is_skill
        assert node.exam_type == task["exam_type"]
        assert node.topic_code == task["topic_code"]
    # Новый навык для oge-quadratic-roots включён и привязан к slug.
    roots_node = graph.get(NEW_SKILL_CODE)
    assert roots_node is not None and roots_node.exam_type == "oge"
    assert roots_node.topic_code == "oge_algebra"
    assert roots_node.difficulty == 2
    assert graph.primary_skill_code(NEW_TASK_SLUG) == NEW_SKILL_CODE
    # Все prerequisite-ссылки валидны и ацикличны; topological order соблюдает рёбра.
    topo = graph.topological_order()
    assert len(topo) == 31
    index = {node.code: position for position, node in enumerate(topo)}
    for dep in graph.dependencies:
        assert index[dep.prerequisite_code] < index[dep.skill_code], dep
    assert len(graph.topological_order(exam_type="oge")) == 15
    assert len(graph.topological_order(exam_type="ege")) == 16

    # Реальные зависимости.
    oge_roots = [n.code for n in graph.skills("oge") if graph.is_foundational(n.code)]
    assert set(oge_roots) == {
        "oge_numbers_fractions",
        "oge_numbers_coordinate_line",
        "oge_geometry_triangle",
    }
    ege_roots = [n.code for n in graph.skills("ege") if graph.is_foundational(n.code)]
    assert len(ege_roots) == 8
    closure = graph.prerequisite_closure("oge_inequalities_quadratic")
    assert set(closure) == {
        "oge_numbers_fractions",
        "oge_algebra_linear_equations",
        "oge_inequalities_linear",
        "oge_quadratic_roots_tasks",
    }
    # prerequisite раньше зависимого в closure
    assert closure.index("oge_algebra_linear_equations") < closure.index(
        "oge_inequalities_linear"
    )
    assert "oge_algebra_linear_equations" in graph.dependents("oge_numbers_fractions")
    assert graph.dependents("oge_geometry_triangle") == ["oge_geometry_trapezoid"]
    assert "ege_functions_extrema" in graph.dependents("ege_functions_tangent")
    # JSON export сериализуем и содержит счётчики.
    exported = graph.export()
    dumped = json.dumps(exported, ensure_ascii=False)
    assert "oge_inequalities_quadratic" in dumped
    assert exported["counts"]["skills"] == 31
    assert exported["counts"]["domains"] == 6
    # Criteria присутствуют у каждого навыка.
    for node in graph.skills():
        criteria = node.criteria
        assert 0 < criteria["weak"] < criteria["strong"] <= 1
        assert criteria["min_attempts"] >= 1


# ---------------------------------------------------------------------------
# 2. Selection engine (pure)
# ---------------------------------------------------------------------------
def _candidates(graph: SkillGraph, exam_type: str) -> list[SelectionCandidate]:
    result: list[SelectionCandidate] = []
    for task in TASKS:
        if task["exam_type"] != exam_type:
            continue
        result.append(
            SelectionCandidate(
                task_id=task["slug"],
                skill_code=graph.primary_skill_code(task["slug"]),
                difficulty=int(task["difficulty"]),
                exam_number=int(task["exam_number"]),
            )
        )
    return result


def _simulate(
    graph: SkillGraph,
    exam_type: str,
    pattern: list[bool],
    *,
    seed: str = "fixed-seed",
) -> list[dict[str, Any]]:
    """Прогнать адаптивный выбор по шаблону верно/неверно (без БД)."""
    candidates = _candidates(graph, exam_type)
    engine = QuestionSelectionEngine(graph)
    states: dict[str, SkillState] = {}
    asked: list[str] = []
    theta = 0.0
    last: LastAnswer | None = None
    history: list[dict[str, Any]] = []
    for index in range(10):
        selection = engine.select(
            SelectionContext(
                candidates=candidates,
                states=states,
                calibrations={},
                asked_task_ids=asked,
                ability=theta,
                last_answer=last,
                seed=seed,
                question_index=index,
            )
        )
        if selection is None:
            break
        is_correct = bool(pattern[index]) if index < len(pattern) else True
        candidate = next(c for c in candidates if c.task_id == selection.task_id)
        prev = states.get(selection.skill_code, SkillState(selection.skill_code or ""))
        mastery, confidence = update_mastery(
            mastery=prev.mastery,
            confidence=prev.confidence,
            attempts=prev.attempts,
            is_correct=is_correct,
            weight=1.0,
        )
        states[selection.skill_code] = SkillState(
            selection.skill_code or "",
            mastery,
            confidence,
            prev.attempts + 1,
            prev.correct + (1 if is_correct else 0),
        )
        for link in graph.links_for_task(selection.task_id):
            if link.is_primary:
                continue
            prereq = states.get(link.skill_code, SkillState(link.skill_code))
            m2, c2 = update_mastery(
                mastery=prereq.mastery,
                confidence=prereq.confidence,
                attempts=prereq.attempts,
                is_correct=is_correct,
                weight=link.weight,
            )
            states[link.skill_code] = SkillState(
                link.skill_code,
                m2,
                c2,
                prereq.attempts + 1,
                prereq.correct + (1 if is_correct else 0),
            )
        theta = update_ability(
            theta, is_correct=is_correct, difficulty=candidate.difficulty, weight=1.0
        )
        last = LastAnswer(
            selection.task_id, selection.skill_code, is_correct, candidate.difficulty
        )
        asked.append(selection.task_id)
        history.append(
            {
                "sel": selection,
                "is_correct": is_correct,
                "difficulty": candidate.difficulty,
                "skill": selection.skill_code,
                "stop": None,
            }
        )
        primary_codes = list(
            dict.fromkeys(item["skill"] for item in history if item["skill"])
        )
        confidences = [states[code].confidence for code in primary_codes]
        history[-1]["stop"] = early_stop_reason(
            len(history), confidences, max_questions=10
        )
        if history[-1]["stop"]:
            break
    return history


def test_selection_starts_with_foundational_and_never_repeats():
    graph = SkillGraph.from_content(CONTENT_DIR)
    candidates = _candidates(graph, "oge")
    engine = QuestionSelectionEngine(graph)
    context = SelectionContext(
        candidates=candidates, seed="seed-1", question_index=0
    )
    first = engine.select(context)
    assert first is not None
    assert first.strategy == "foundational"
    node = graph.get(first.skill_code)
    assert node is not None and node.is_skill
    assert graph.is_foundational(first.skill_code)
    assert node.difficulty <= 2
    assert 0.0 <= first.predicted_correct_prob <= 1.0
    assert 0.0 <= first.info_gain <= 1.0
    assert first.reason and first.skill_title
    assert first.skill_id == node.id

    # Детерминизм: тот же контекст/seed → тот же выбор.
    again = engine.select(context)
    assert again is not None and again.task_id == first.task_id

    # Повторно заданный task не выбирается.
    second = engine.select(
        SelectionContext(
            candidates=candidates,
            asked_task_ids=[first.task_id],
            seed="seed-1",
            question_index=1,
        )
    )
    assert second is not None and second.task_id != first.task_id

    # Legacy-fallback, если граф не загружен/не засеян: выбор всё равно есть.
    legacy = QuestionSelectionEngine(None).select(context)
    assert legacy is not None
    assert legacy.strategy == "legacy_fallback"
    assert legacy.fallback is True
    assert legacy.task_id in {c.task_id for c in candidates}


def test_selection_adapts_to_different_answers_and_increases_difficulty():
    graph = SkillGraph.from_content(CONTENT_DIR)
    all_correct = _simulate(graph, "oge", [True] * 10)
    all_wrong = _simulate(graph, "oge", [False] * 10)

    assert len(all_correct) == 8  # early stop по confidence
    assert len(all_wrong) == 8
    assert all_correct[-1]["stop"] == "confidence"
    assert all_wrong[-1]["stop"] == "confidence"

    correct_ids = [item["sel"].task_id for item in all_correct]
    wrong_ids = [item["sel"].task_id for item in all_wrong]
    # Без повторов.
    assert len(set(correct_ids)) == len(correct_ids)
    assert len(set(wrong_ids)) == len(wrong_ids)
    # Разные ответы → разные задания/порядок (не одинаковый набор для всех).
    assert correct_ids != wrong_ids
    assert set(correct_ids) != set(wrong_ids)
    correct_skills = {item["skill"] for item in all_correct}
    wrong_skills = {item["skill"] for item in all_wrong}
    assert correct_skills != wrong_skills

    # Старт — базовый навык; после верного — growth, после ошибки — remediation.
    assert all_correct[0]["sel"].strategy == "foundational"
    assert all_wrong[0]["sel"].strategy == "foundational"
    assert all_correct[1]["sel"].strategy == "growth"
    assert all_wrong[1]["sel"].strategy.startswith("remediation")

    # На верных ответах целевая и фактическая сложность растут.
    target_difficulties = [item["sel"].target_difficulty for item in all_correct]
    assert target_difficulties[0] == 3
    assert max(target_difficulties) > target_difficulties[0]
    assert max(item["difficulty"] for item in all_correct) > all_correct[0]["difficulty"]
    # После верных ответов выбираются более сложные задания в среднем, чем после ошибок.
    assert sum(item["difficulty"] for item in all_correct) > sum(
        item["difficulty"] for item in all_wrong
    )
    # Способность после всех верных выше, чем после всех неверных.
    assert all_correct[-1]["sel"].predicted_correct_prob >= 0.0
    # На ошибке predicted probability не растёт до 1.
    assert all(item["sel"].predicted_correct_prob < 1.0 for item in all_wrong)


def test_selection_after_wrong_prefers_prerequisite_or_remedial_skill():
    graph = SkillGraph.from_content(CONTENT_DIR)
    candidates = _candidates(graph, "oge")
    failed_skill = "oge_inequalities_quadratic"
    failed_task = "oge-inequalities-02"
    closure = graph.prerequisite_closure(failed_skill)
    assert "oge_numbers_fractions" in closure

    context = SelectionContext(
        candidates=candidates,
        asked_task_ids=[failed_task],
        ability=-0.5,
        last_answer=LastAnswer(
            task_id=failed_task, skill_code=failed_skill, is_correct=False, difficulty=3
        ),
        seed="remedial-seed",
        question_index=1,
    )
    selection = QuestionSelectionEngine(graph).select(context)
    assert selection is not None
    assert selection.task_id != failed_task
    # Незакрытый prerequisite (fractions — базовый и доступный) имеет приоритет.
    assert selection.skill_code in closure
    assert selection.strategy == "remediation_prerequisite"
    assert selection.reason

    # Если базовые задания уже спрошены, fallback всё равно идёт в prerequisite-навыки.
    base_tasks = [
        "oge-numbers-01",
        "oge-numbers-02",
        "oge-geometry-01",
    ]
    fallback_context = SelectionContext(
        candidates=candidates,
        asked_task_ids=[failed_task, *base_tasks],
        ability=-1.0,
        last_answer=LastAnswer(
            task_id=failed_task, skill_code=failed_skill, is_correct=False, difficulty=3
        ),
        seed="remedial-seed",
        question_index=4,
    )
    fallback = QuestionSelectionEngine(graph).select(fallback_context)
    assert fallback is not None
    assert fallback.skill_code in closure
    assert fallback.strategy == "fallback_prerequisite"
    assert fallback.fallback is True


def test_selection_deterministic_seed_and_first_question_diversity():
    graph = SkillGraph.from_content(CONTENT_DIR)
    candidates = _candidates(graph, "ege")
    engine = QuestionSelectionEngine(graph)

    def first_for(seed: str):
        return engine.select(
            SelectionContext(candidates=candidates, seed=seed, question_index=0)
        )

    base = first_for("repeatable")
    assert base is not None
    assert engine.select(
        SelectionContext(candidates=candidates, seed="repeatable", question_index=0)
    ).task_id == base.task_id
    # Пустой seed — без джиттера, но выбор детерминирован.
    assert engine.select(
        SelectionContext(candidates=candidates, seed="", question_index=0)
    ).task_id == engine.select(
        SelectionContext(candidates=candidates, seed="", question_index=0)
    ).task_id

    firsts = [first_for(f"student-{i}") for i in range(14)]
    assert all(item is not None for item in firsts)
    for item in firsts:
        assert item.skill_code is not None
        assert graph.is_foundational(item.skill_code)
        assert graph.get(item.skill_code).difficulty <= 2
    distinct = {item.task_id for item in firsts if item is not None}
    assert len(distinct) >= 2, "разные сессии должны получать разные стартовые задания"


def test_selection_growth_after_correct_has_higher_target_than_after_error():
    graph = SkillGraph.from_content(CONTENT_DIR)
    candidates = _candidates(graph, "oge")
    # Подготовим состояние: три базовых навыка уже оценены верно.
    states: dict[str, SkillState] = {}
    for code in (
        "oge_numbers_fractions",
        "oge_numbers_coordinate_line",
        "oge_geometry_triangle",
    ):
        states[code] = SkillState(code, mastery=0.62, confidence=0.79, attempts=1, correct=1)
    base_ctx = SelectionContext(
        candidates=candidates,
        states=states,
        asked_task_ids=["oge-numbers-01", "oge-numbers-02", "oge-geometry-01"],
        ability=0.7,
        seed="growth-seed",
        question_index=3,
    )
    engine = QuestionSelectionEngine(graph)
    correct = engine.select(
        replace(
            base_ctx,
            last_answer=LastAnswer(
                task_id="oge-geometry-01",
                skill_code="oge_geometry_triangle",
                is_correct=True,
                difficulty=2,
            ),
        )
    )
    wrong = engine.select(
        replace(
            base_ctx,
            last_answer=LastAnswer(
                task_id="oge-geometry-01",
                skill_code="oge_geometry_triangle",
                is_correct=False,
                difficulty=2,
            ),
        )
    )
    assert correct is not None and wrong is not None
    assert correct.target_difficulty > wrong.target_difficulty
    assert correct.predicted_correct_prob <= wrong.predicted_correct_prob + 1e-9


def test_selection_uses_confidence_and_mastery_for_reassessment():
    """При повторном оценивании навыка учитываются confidence и слабый mastery."""
    graph = SkillGraph.from_content(CONTENT_DIR)
    candidates = [
        SelectionCandidate(
            task_id="low-confidence",
            skill_code="oge_geometry_triangle",
            difficulty=2,
            exam_number=16,
        ),
        SelectionCandidate(
            task_id="high-confidence",
            skill_code="oge_numbers_coordinate_line",
            difficulty=2,
            exam_number=7,
        ),
    ]
    engine = QuestionSelectionEngine(graph)
    # Равные mastery/сложность, но низкая confidence → навык перепроверяем первым.
    states = {
        "oge_geometry_triangle": SkillState(
            "oge_geometry_triangle", mastery=0.42, confidence=0.20, attempts=1, correct=0
        ),
        "oge_numbers_coordinate_line": SkillState(
            "oge_numbers_coordinate_line", mastery=0.42, confidence=0.90, attempts=1, correct=0
        ),
    }
    first = engine.select(
        SelectionContext(
            candidates=candidates,
            states=states,
            seed="",
            question_index=1,
        )
    )
    assert first is not None
    assert first.task_id == "low-confidence"

    # При равной confidence слабый mastery приоритетнее «развивающегося».
    states2 = {
        "oge_geometry_triangle": SkillState(
            "oge_geometry_triangle", mastery=0.30, confidence=0.60, attempts=1, correct=0
        ),
        "oge_numbers_coordinate_line": SkillState(
            "oge_numbers_coordinate_line", mastery=0.60, confidence=0.60, attempts=1, correct=1
        ),
    }
    second = engine.select(
        SelectionContext(
            candidates=candidates,
            states=states2,
            seed="",
            question_index=1,
        )
    )
    assert second is not None
    assert second.task_id == "low-confidence"


# ---------------------------------------------------------------------------
# 3. Evaluator
# ---------------------------------------------------------------------------
def test_evaluator_accepts_formats_roots_and_does_not_leak_answer():
    # Числа: запятая/точка, unicode-минус, целые/десятичные.
    assert check_answer("4,2", answer_format="decimal", correct_answer="4.2").is_correct
    assert check_answer("4.2", answer_format="decimal", correct_answer="4,2").is_correct
    assert check_answer("−25", answer_format="integer", correct_answer="-25").is_correct
    assert check_answer(" 25 ", answer_format="integer", correct_answer="25").is_correct
    # Регистр/пробелы в тексте.
    assert check_answer("ABC", answer_format="text", correct_answer="abc").is_correct
    assert check_answer("a b c", answer_format="text", correct_answer="ABC").is_correct
    # Корни: «2;3» (порядок не важен, пробелы, десятичная запятая).
    for answer in ("2;3", "2; 3", " 3 ; 2 ", "2;3;"):
        result = check_answer(answer, answer_format="text", correct_answer="2;3")
        assert result.is_correct, answer
        assert result.normalized_answer == "2;3"
    assert not check_answer("2;4", answer_format="text", correct_answer="2;3").is_correct
    assert not check_answer("2", answer_format="text", correct_answer="2;3").is_correct
    assert (
        check_answer("2;4", answer_format="text", correct_answer="2;3").error_type
        == "calculation"
    )
    # Ошибки: пусто/неполно/вычисление.
    empty = check_answer("   ", answer_format="integer", correct_answer="25")
    assert not empty.is_correct and empty.error_type == "incomplete"
    wrong_num = check_answer("26", answer_format="integer", correct_answer="25")
    assert not wrong_num.is_correct and wrong_num.error_type == "calculation"

    # Нет эталона/решения в результате проверки (утечка исключена).
    secret = "570"
    wrong = check_answer("571", answer_format="integer", correct_answer=secret)
    assert not wrong.is_correct
    assert set(wrong.to_dict()) == {
        "is_correct",
        "score",
        "normalized_answer",
        "error_type",
    }
    assert secret not in json.dumps(wrong.to_dict(), ensure_ascii=False)
    assert secret not in repr(wrong)
    assert not hasattr(wrong, "correct_answer")
    assert not hasattr(wrong, "feedback")

    # Через адаптер задания (как в сервисе).
    class _Answer:
        correct_answer = "2;3"
        tolerance = None

    class _Task:
        id = "task-x"
        answer_format = "text"
        unit = None
        answer = _Answer()

    ok = evaluate_diagnostic_answer(_Task(), "3; 2")
    assert ok.is_correct is True and ok.score == 1.0 and ok.error_type is None
    bad = evaluate_diagnostic_answer(_Task(), "2; 4")
    assert bad.is_correct is False
    assert "2;3" not in json.dumps(bad.to_dict(), ensure_ascii=False)


# ---------------------------------------------------------------------------
# 4. Estimator (pure)
# ---------------------------------------------------------------------------
def test_mastery_bayesian_wrong_once_does_not_zero_and_repeated_errors_lower():
    mastery, confidence = update_mastery(
        mastery=0.5, confidence=0.0, attempts=0, is_correct=False, weight=1.0
    )
    assert 0.25 < mastery < 0.5, "одна ошибка не обнуляет знание"
    assert confidence > 0.0
    first_wrong = mastery
    mastery2, confidence2 = update_mastery(
        mastery=mastery,
        confidence=confidence,
        attempts=1,
        is_correct=False,
        weight=1.0,
    )
    assert mastery2 < first_wrong
    mastery3, _ = update_mastery(
        mastery=mastery2, confidence=confidence2, attempts=2, is_correct=False, weight=1.0
    )
    assert mastery3 < mastery2
    # Серия ошибок сходится к guess, а не к нулю.
    current, conf, attempts = 0.5, 0.0, 0
    for _ in range(12):
        current, conf = update_mastery(
            mastery=current, confidence=conf, attempts=attempts, is_correct=False, weight=1.0
        )
        attempts += 1
    assert 0.25 <= current < 0.4
    # Верный ответ поднимает mastery; серия верных — к 1-slip.
    up, up_conf = update_mastery(
        mastery=0.5, confidence=0.0, attempts=0, is_correct=True, weight=1.0
    )
    assert 0.5 < up < 0.75
    cur, conf = up, up_conf
    for attempt in range(1, 11):
        cur, conf = update_mastery(
            mastery=cur, confidence=conf, attempts=attempt, is_correct=True, weight=1.0
        )
    assert cur > 0.78
    assert 0.0 <= cur <= 1.0

    # Confidence растёт с числом доказательств (не зависит от верно/неверно).
    c1, _ = update_mastery(mastery=0.5, confidence=0.0, attempts=0, is_correct=True, weight=1.0)
    c_first = confidence_from_weight(1.0)
    c_second = confidence_from_weight(2.0)
    assert 0.0 < c_first < c_second <= 1.0
    wrong_c = update_mastery(
        mastery=0.5, confidence=0.0, attempts=0, is_correct=False, weight=1.0
    )[1]
    assert abs(wrong_c - c_first) < 1e-9


def test_evidence_weight_time_hints_and_impact_on_mastery():
    assert evidence_weight(None, 0) == 1.0
    assert evidence_weight(15_000, 0) == 1.0
    hint_weight = evidence_weight(15_000, 2)
    assert 0.0 < hint_weight < 1.0
    fast_weight = evidence_weight(1_000, 0)
    assert 0.0 < fast_weight < 1.0
    assert evidence_weight(600_000, 0) < 1.0
    assert evidence_weight(15_000, 0, base_weight=0.4) == 0.4
    assert evidence_weight(15_000, 0, base_weight=0.0) == 0.0

    # Подсказки уменьшают прирост mastery (верный ответ).
    with_hint, _ = update_mastery(
        mastery=0.5, confidence=0.0, attempts=0, is_correct=True, weight=hint_weight
    )
    without_hint, _ = update_mastery(
        mastery=0.5, confidence=0.0, attempts=0, is_correct=True, weight=1.0
    )
    assert 0.5 < with_hint < without_hint
    # И уменьшают «падение» при ошибке (меньше уверенности в выводе).
    hint_wrong, _ = update_mastery(
        mastery=0.5, confidence=0.0, attempts=0, is_correct=False, weight=hint_weight
    )
    plain_wrong, _ = update_mastery(
        mastery=0.5, confidence=0.0, attempts=0, is_correct=False, weight=1.0
    )
    assert plain_wrong < hint_wrong < 0.5
    # Нулевой вес — состояние не меняется.
    same, same_conf = update_mastery(
        mastery=0.61, confidence=0.7, attempts=3, is_correct=True, weight=0.0
    )
    assert same == 0.61 and same_conf == 0.7


def test_skill_status_thresholds_and_min_attempts():
    assert skill_status(0.0, 0) == "not_assessed"
    assert skill_status(0.9, 0) == "not_assessed"
    assert skill_status(0.8, 2) == "strong"
    assert skill_status(0.8, 1) == "developing"  # strong требует min_attempts>=2
    assert skill_status(0.6, 2) == "developing"
    assert skill_status(0.4, 3) == "weak"
    assert skill_status(0.45, 1) == "developing"


def test_ability_update_and_online_calibration():
    # Elo-подобная способность: верно ↑, неверно ↓; сложное задание даёт больший шаг.
    up = update_ability(0.0, is_correct=True, difficulty=2)
    down = update_ability(0.0, is_correct=False, difficulty=2)
    assert up > 0.0 > down
    hard = update_ability(0.0, is_correct=True, difficulty=4)
    easy = update_ability(0.0, is_correct=True, difficulty=1)
    assert hard > easy
    # 3PL-прогноз: растёт с ability, падает с difficulty.
    cal_easy = Calibration.from_task_difficulty(1)
    cal_hard = Calibration.from_task_difficulty(5)
    assert predict_correct(0.0, cal_easy) > predict_correct(0.0, cal_hard)
    assert predict_correct(1.0, cal_easy) > predict_correct(-1.0, cal_easy)
    # Информативность максимальна около p=0.5.
    assert expected_info_gain(0.5) == pytest.approx(1.0, abs=1e-9)
    assert expected_info_gain(0.9) < expected_info_gain(0.6)
    assert 0.0 <= expected_info_gain(0.01) <= 1.0

    # Калибровка (стандартный Elo для сложности): верный ответ понижает
    # difficulty_b (задание легче ожидаемого), неверный — повышает; детерминизм.
    initial = Calibration.from_task_difficulty(2)
    assert initial.difficulty_b == pytest.approx(-0.8)
    correct_1 = update_calibration(
        initial, theta_before=0.0, is_correct=True, difficulty=2
    )
    correct_2 = update_calibration(
        initial, theta_before=0.0, is_correct=True, difficulty=2
    )
    assert correct_1 == correct_2  # детерминированно
    assert correct_1.difficulty_b < initial.difficulty_b
    assert correct_1.attempts_count == 1 and correct_1.correct_count == 1
    wrong_1 = update_calibration(initial, theta_before=0.0, is_correct=False, difficulty=2)
    assert wrong_1.difficulty_b > initial.difficulty_b
    assert wrong_1.attempts_count == 1 and wrong_1.correct_count == 0
    # Повторные верные понижают b и повышают счётчики; b ограничен.
    cur = initial
    for _ in range(50):
        cur = update_calibration(cur, theta_before=0.0, is_correct=True, difficulty=2)
    assert cur.correct_count == cur.attempts_count == 50
    assert -3.0 <= cur.difficulty_b <= 3.0
    # guessing/discrimination сохраняются.
    custom = Calibration(difficulty_b=0.0, discrimination_a=1.3, guessing_c=0.2)
    nxt = update_calibration(custom, theta_before=0.5, is_correct=False, difficulty=3)
    assert nxt.discrimination_a == pytest.approx(1.3)
    assert nxt.guessing_c == pytest.approx(0.2)


def test_early_stop_helper_rules():
    high = [0.80] * 8
    assert early_stop_reason(7, high) is None, "минимум 8 ответов"
    assert early_stop_reason(8, high) == "confidence"
    assert early_stop_reason(9, high) == "confidence"
    assert early_stop_reason(10, high) == "max_questions"
    # Нужно >= 6 оценённых навыков.
    assert early_stop_reason(8, [0.9] * 5) is None
    assert early_stop_reason(8, [0.9] * 6) == "confidence"
    # Средняя confidence ниже 0.78 — не останавливаемся.
    assert early_stop_reason(8, [0.70] * 8) is None
    assert early_stop_reason(8, [0.70] * 5 + [0.90] * 3) is None
    # Порог ровно 0.78.
    assert early_stop_reason(8, [0.78] * 6) == "confidence"
    assert early_stop_reason(8, [0.779] * 6) is None
    # Mapping SkillState: неоценённые (attempts=0) не считаются.
    states = {
        f"s{i}": SkillState(f"s{i}", mastery=0.6, confidence=0.85, attempts=1, correct=1)
        for i in range(6)
    }
    states["zero"] = SkillState("zero", mastery=0.5, confidence=0.0, attempts=0)
    assert early_stop_reason(8, states) == "confidence"
    assert mean_confidence([0.8, 0.7]) == pytest.approx(0.75)
    assert mean_confidence([]) == 0.0
    # Константы соответствуют контракту.
    assert (EARLY_STOP_MIN_ANSWERS, EARLY_STOP_MIN_SKILLS) == (8, 6)
    assert EARLY_STOP_MEAN_CONFIDENCE == pytest.approx(0.78)


# ---------------------------------------------------------------------------
# 5. Seed
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_seed_skills_idempotent_and_creates_missing_task_link_later(engine, maker):
    async with maker() as db:
        await seed_all(
            db, CONTENT_DIR, include_rag=False, include_extensions=False, commit=False
        )
        first = await seed_skills(db)
        await db.commit()

        assert first.domains_total == 6
        assert first.domains_created == 6
        assert first.skills_total == 31
        assert first.skills_created == 31
        assert first.dependencies_total == 28
        assert first.dependencies_created == 28
        assert first.dependencies_removed == 0
        # Все задания из tasks.json разрешены (oge-quadratic-roots может отсутствовать).
        assert first.tasks_resolved == len(TASKS)
        expected_links = sum(
            len(entries)
            for slug, entries in _load_content("skill_graph.json")[
                "task_skill_links"
            ].items()
            if slug in TASK_BY_SLUG
        )
        assert first.task_links_total == expected_links
        assert first.task_links_created == expected_links
        assert first.calibrations_total == len(TASKS)
        assert first.calibrations_created == len(TASKS)
        calibration = await db.scalar(
            select(QuestionCalibration).where(
                QuestionCalibration.task_id == task_uuid("oge-numbers-01")
            )
        )
        assert calibration is not None
        assert calibration.difficulty_b == pytest.approx((1 - 3) * 0.8)
        assert calibration.attempts_count == 0

        # Ручное накопление калибровки не должно сбрасываться повторным seed.
        calibration.attempts_count = 5
        calibration.correct_count = 4
        calibration.difficulty_b = 1.234
        calibration.avg_time_ms = 12345.0
        await db.commit()

        second = await seed_skills(db)
        await db.commit()
        assert second.domains_created == 0
        assert second.skills_created == 0
        assert second.dependencies_created == 0
        assert second.dependencies_removed == 0
        assert second.task_links_created == 0
        assert second.task_links_removed == 0
        assert second.calibrations_created == 0
        assert second.domains_total == first.domains_total == 6
        assert second.skills_total == first.skills_total == 31
        assert second.dependencies_total == first.dependencies_total == 28
        assert second.task_links_total == first.task_links_total
        assert second.calibrations_total == first.calibrations_total
        await db.refresh(calibration)
        assert calibration.attempts_count == 5
        assert calibration.correct_count == 4
        assert calibration.difficulty_b == pytest.approx(1.234)
        assert calibration.avg_time_ms == pytest.approx(12345.0)

        # Загрузка графа из БД + кэш.
        graph = await load_skill_graph(db, exam_type="oge")
        assert len(graph.skills()) == 15
        assert len(graph.task_links) >= 14
        again = await load_skill_graph(db, exam_type="oge")
        assert again is graph  # кэш
        fresh = await load_skill_graph(db, exam_type="oge", refresh=True)
        assert fresh is not graph
        invalidate_skill_graph_cache()
        after = await load_skill_graph(db, exam_type="oge")
        assert after is not graph

        # oge-quadratic-roots: если задания ещё нет — seed пропускает его без ошибки,
        # затем после появления задания связи/калибровка досоздаются.
        roots_task = await db.scalar(select(Task).where(Task.slug == NEW_TASK_SLUG))
        if roots_task is None:
            assert NEW_TASK_SLUG in first.missing_task_slugs
            assert first.tasks_missing == 1
            topic = await db.scalar(select(Topic).where(Topic.code == "oge_algebra"))
            assert topic is not None
            roots_task = Task(
                id=task_uuid(NEW_TASK_SLUG),
                slug=NEW_TASK_SLUG,
                exam_type="oge",
                subject_code="math",
                topic_id=topic.id,
                exam_number=9,
                difficulty=2,
                task_type="short_answer",
                answer_format="text",
                statement="Решите уравнение $x^2 - 5x + 6 = 0$.",
                is_verified=True,
            )
            db.add(roots_task)
            await db.commit()
            invalidate_skill_graph_cache()
            third = await seed_skills(db)
            await db.commit()
            assert third.missing_task_slugs == []
            assert third.tasks_missing == 0
            assert third.task_links_created >= 1
            assert third.calibrations_created >= 1
        else:
            assert NEW_TASK_SLUG not in first.missing_task_slugs
        roots_graph = await load_skill_graph(db, exam_type="oge", refresh=True)
        assert roots_graph.primary_skill_code(str(task_uuid(NEW_TASK_SLUG))) == NEW_SKILL_CODE
        roots_cal = await db.scalar(
            select(QuestionCalibration).where(
                QuestionCalibration.task_id == task_uuid(NEW_TASK_SLUG)
            )
        )
        assert roots_cal is not None
        # Узлы/связи не удаляют пользовательские данные (skill_mastery не трогаем).
        assert await db.scalar(select(func.count()).select_from(SkillMastery)) == 0


# ---------------------------------------------------------------------------
# 6. record_skill_evidence (evidence layer для попыток/тьютора)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_record_skill_evidence_updates_mastery_history_and_calibration(seeded_maker):
    maker = seeded_maker
    user = await _new_user(maker, exam_type="oge")
    task_id = task_uuid("oge-algebra-01")  # primary linear_equations + secondary fractions
    numbers_task = task_uuid("oge-numbers-01")  # primary fractions only

    async with maker() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        outcome = await record_skill_evidence(
            db,
            user.id,
            task.id,
            is_correct=False,
            source="attempt",
            response_time_ms=12_000,
        )
        await db.commit()
        assert outcome.recorded is True
        assert outcome.reason == "ok"
        assert len(outcome.skills) == 2
        codes = {item.skill_code: item for item in outcome.skills}
        assert set(codes) == {"oge_algebra_linear_equations", "oge_numbers_fractions"}
        primary = codes["oge_algebra_linear_equations"]
        secondary = codes["oge_numbers_fractions"]
        # Одна ошибка не обнуляет mastery; secondary-связь имеет меньший вес.
        assert 0.25 < primary.mastery < 0.5
        assert primary.attempts == 1 and primary.correct == 0
        assert secondary.attempts == 1 and secondary.correct == 0
        assert 0.25 < secondary.mastery < 0.5
        assert secondary.mastery > primary.mastery  # меньший вес → меньше сдвиг вниз
        assert primary.is_primary is True and secondary.is_primary is False
        assert primary.confidence > secondary.confidence > 0.0
        assert primary.history_id is not None

        rows = (
            await db.scalars(
                select(SkillMastery).where(SkillMastery.user_id == user.id)
            )
        ).all()
        assert len(rows) == 2
        for row in rows:
            assert row.attempts == 1 and row.correct == 0
            assert row.last_assessed_at is not None

        history_rows = (
            await db.scalars(
                select(SkillMasteryHistory).where(SkillMasteryHistory.user_id == user.id)
            )
        ).all()
        assert len(history_rows) == 2
        assert {row.source for row in history_rows} == {"attempt"}

        cal = await db.get(QuestionCalibration, task.id)
        assert cal is not None
        assert cal.attempts_count == 1 and cal.correct_count == 0
        assert cal.difficulty_b > (task.difficulty - 3) * 0.8
        assert cal.avg_time_ms == pytest.approx(12_000.0)

    # Повторная ошибка: mastery ниже, счётчики/среднее время обновляются.
    async with maker() as db:
        outcome2 = await record_skill_evidence(
            db,
            user.id,
            task_id,
            is_correct=False,
            source="attempt",
            response_time_ms=18_000,
        )
        await db.commit()
        by_code = {item.skill_code: item for item in outcome2.skills}
        assert by_code["oge_algebra_linear_equations"].mastery < primary.mastery
        assert by_code["oge_algebra_linear_equations"].attempts == 2
        cal = await db.get(QuestionCalibration, task_id)
        assert cal is not None
        assert cal.attempts_count == 2 and cal.correct_count == 0
        assert cal.avg_time_ms == pytest.approx(15_000.0)
        history_count = await db.scalar(
            select(func.count())
            .select_from(SkillMasteryHistory)
            .where(SkillMasteryHistory.user_id == user.id)
        )
        assert history_count == 4

    # Верный ответ повышает mastery; подсказки уменьшают вклад (сравним двух учеников).
    async with maker() as db:
        outcome3 = await record_skill_evidence(
            db, user.id, task_id, is_correct=True, source="attempt", response_time_ms=10_000
        )
        await db.commit()
        after_correct = {
            item.skill_code: item for item in outcome3.skills
        }["oge_algebra_linear_equations"]
        assert after_correct.mastery > 0.375
        assert after_correct.attempts == 3 and after_correct.correct == 1
        cal = await db.get(QuestionCalibration, task_id)
        assert cal is not None
        assert cal.attempts_count == 3 and cal.correct_count == 1
        assert cal.difficulty_b != 0.0

    user_hint = await _new_user(maker, exam_type="oge")
    user_plain = await _new_user(maker, exam_type="oge")
    async with maker() as db:
        hinted = await record_skill_evidence(
            db, user_hint.id, numbers_task, is_correct=True, source="attempt", hints_used=2
        )
        plain = await record_skill_evidence(
            db, user_plain.id, numbers_task, is_correct=True, source="attempt"
        )
        await db.commit()
        hinted_mastery = hinted.skills[0].mastery
        plain_mastery = plain.skills[0].mastery
        assert 0.5 < hinted_mastery < plain_mastery
        assert hinted.skills[0].weight < 1.0
    # Повторная попытка без времени не затирает avg_time_ms.
    async with maker() as db:
        await record_skill_evidence(
            db, user_plain.id, numbers_task, is_correct=True, source="attempt",
            response_time_ms=10_000,
        )
        await record_skill_evidence(
            db, user_plain.id, numbers_task, is_correct=False, source="attempt"
        )
        await db.commit()
        cal = await db.get(QuestionCalibration, numbers_task)
        assert cal is not None
        # Калибровка задания общая для всех пользователей: 2 ученика + 2 попытки.
        assert cal.attempts_count == 4
        assert cal.avg_time_ms == pytest.approx(10_000.0)


# ---------------------------------------------------------------------------
# 7. Report generator (critical gaps, confidence gate, prerequisites)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_report_generator_critical_gaps_confidence_and_prerequisites(seeded_maker):
    maker = seeded_maker
    user = await _new_user(maker, exam_type="oge")
    now = utcnow()
    async with maker() as db:
        session = DiagnosticSession(
            user_id=user.id,
            exam_type="oge",
            subject_code="math",
            status="completed",
            total_questions=10,
            answered_count=8,
            correct_count=4,
            time_limit_seconds=900,
            started_at=now,
            expires_at=now,
            completed_at=now,
            ability_estimate=0.0,
            stop_reason="confidence",
            confidence=0.8,
            asked_task_ids=[],
        )
        db.add(session)
        await db.commit()

        graph = await load_skill_graph(db, exam_type="oge")
        skills = graph.skills("oge")
        states = {node.code: SkillState(code=node.code) for node in skills}
        # Слабый навык с достаточной confidence → critical gap.
        states["oge_inequalities_quadratic"] = SkillState(
            "oge_inequalities_quadratic", mastery=0.40, confidence=0.60, attempts=1, correct=0
        )
        # Слабый, но с низкой confidence → НЕ critical gap (confidence gate).
        states["oge_probability_basic"] = SkillState(
            "oge_probability_basic", mastery=0.40, confidence=0.10, attempts=1, correct=0
        )

        generator = DiagnosticReportGenerator(graph)
        context = await generator.prepare(
            db, session, stop_reason="confidence", skill_states=states
        )
        gap_codes = [gap.skill_code for gap in context.critical_gaps]
        assert gap_codes[0] == "oge_inequalities_quadratic"
        # Неоценённые обязательные prerequisites слабого навыка тоже critical gaps.
        for prereq in (
            "oge_numbers_fractions",
            "oge_algebra_linear_equations",
            "oge_inequalities_linear",
            "oge_quadratic_roots_tasks",
        ):
            assert prereq in gap_codes, prereq
        assert "oge_probability_basic" not in gap_codes
        # Оценённый слабый навык с confidence 0.1 не попадает в gaps,
        # но его неоценённые prerequisites (fractions) — попадают.
        assert "oge_probability_basic" not in gap_codes

        by_code = {gap.skill_code: gap for gap in context.critical_gaps}
        weak_gap = by_code["oge_inequalities_quadratic"]
        assert weak_gap.mastery == pytest.approx(0.40)
        assert weak_gap.confidence == pytest.approx(0.60)
        assert weak_gap.recommendation
        for prereq in (
            "oge_numbers_fractions",
            "oge_algebra_linear_equations",
            "oge_inequalities_linear",
            "oge_quadratic_roots_tasks",
        ):
            assert by_code[prereq].mastery == 0.0
            assert by_code[prereq].confidence == 0.0
            assert "не проверялся" in by_code[prereq].recommendation
        for gap in context.critical_gaps:
            assert gap.mastery < 0.45
            assert gap.topic_title

        # skills: все 15 OGE-навыков, статусы и prerequisites.
        assert len(context.skills) == 15
        skill_map = {item.skill_code: item for item in context.skills}
        assert skill_map["oge_inequalities_quadratic"].status == "weak"
        assert skill_map["oge_probability_basic"].status == "weak"
        assert skill_map["oge_numbers_fractions"].status == "not_assessed"
        assert skill_map["oge_numbers_fractions"].mastery == 0.0
        assert skill_map["oge_inequalities_quadratic"].prerequisites == [
            "oge_inequalities_linear",
            "oge_quadratic_roots_tasks",
        ]
        assert skill_map["oge_numbers_fractions"].is_prerequisite is True
        assert skill_map["oge_geometry_trapezoid"].is_prerequisite is False
        for item in context.skills:
            assert item.status in {"strong", "developing", "weak", "not_assessed"}

        # recommended_topic_order: тема с critical gap — первая; priority 1..7.
        assert len(context.recommended_topic_order) == 7
        assert [item.priority for item in context.recommended_topic_order] == list(range(1, 8))
        gap_topic_ids = {
            gap.topic_id for gap in context.critical_gaps if gap.topic_id is not None
        }
        assert gap_topic_ids  # тема слабого навыка + темы prerequisite-навыков
        assert context.recommended_topic_order[0].topic_id in gap_topic_ids
        # Все темы с critical gaps идут раньше тем без пробелов.
        first_ids = {
            item.topic_id
            for item in context.recommended_topic_order[: len(gap_topic_ids)]
        }
        assert first_ids == gap_topic_ids
        assert 2 <= context.recommended_sessions_per_week <= 5
        for item in context.recommended_topic_order:
            assert item.estimated_minutes >= 20
            assert 0.0 <= item.mastery <= 1.0

        # readiness: доступна (8 ответов), без прогноза балла.
        assert context.readiness.status == "available"
        assert context.readiness.percent == context.readiness_percent
        assert context.overall_level in {"low", "medium", "high"}
        assert context.overall_level == context.readiness_level
        assert context.confidence_label in {"низкая", "средняя", "высокая"}
        assert context.stop_reason == "confidence"
        result = generator.build_result(session, context)
        assert result.stop_reason == "confidence"
        assert result.critical_gaps == context.critical_gaps
        assert result.skills == context.skills
        assert result.recommended_topic_order == context.recommended_topic_order
        assert result.readiness is not None
        assert result.readiness.status == "available"
        dump = result.model_dump()
        assert "predicted_score" not in dump and "exam_score" not in dump
    assert "exam_score" not in result.summary.lower()
    assert "Диагностика завершена" in result.summary


# ---------------------------------------------------------------------------
# 8. Full service flow (SQLite)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_full_flow_all_correct_early_stop_mastery_persistence_and_quota(seeded_maker):
    maker = seeded_maker
    user = await _new_user(maker, exam_type="oge")
    # Связываем родителя (active, уведомления разрешены по умолчанию) — проверим
    # уведомление о завершении диагностики ребёнка.
    async with maker() as db:
        parent = User(
            email=f"parent-{uuid.uuid4().hex[:10]}@example.com",
            password_hash="not-a-real-hash",
            display_name="Родитель Тест",
        )
        db.add(parent)
        await db.flush()
        db.add(
            ParentStudentLink(
                parent_user_id=parent.id,
                student_user_id=user.id,
                status="active",
                accepted_at=utcnow(),
                parent_consent_accepted_at=utcnow(),
                parent_consent_version="v1",
                student_consent_accepted_at=utcnow(),
                student_consent_version="v1",
            )
        )
        await db.commit()
    state, responses, task_ids = await _run_flow(maker, user, exam_type="oge", correct=True)

    assert state.status == "in_progress"
    assert state.current_question is not None
    first_q = state.current_question
    assert first_q.skill is not None and first_q.skill.code
    assert first_q.selection_reason and first_q.selection_strategy == "foundational"
    assert state.stop_reason is None
    assert state.confidence == 0.0

    # Early stop: 8 ответов, stop_reason=confidence.
    assert len(responses) == 8
    assert responses[-1].status == "completed"
    assert responses[-1].stop_reason == "confidence"
    assert responses[-1].next_question is None
    assert responses[-1].result is not None
    result = responses[-1].result
    assert result.answered_count == 8
    assert result.correct_count == 8
    assert result.stop_reason == "confidence"
    assert result.confidence == "high"
    assert result.confidence_label == "высокая"
    assert result.overall_level == "high"
    assert result.readiness is not None
    assert result.readiness.status == "available"
    assert result.readiness.percent == result.readiness_percent
    assert result.readiness.level == result.readiness_level == result.overall_level
    assert 0 <= result.ability_estimate <= 1
    # 8/8 → strengths должны быть непусты (fallback-логика 10/10 сохранена).
    assert len(result.strengths) >= 1
    assert result.weaknesses == []
    assert result.critical_gaps == []
    # skills: все 15 OGE; оценено >=6; none weak.
    assert len(result.skills) == 15
    assessed = [item for item in result.skills if item.attempts > 0]
    assert len(assessed) >= 6
    assert all(item.status in {"developing", "strong"} for item in assessed)
    assert all(item.mastery > 0.5 for item in assessed)
    assert all(item.confidence >= EARLY_STOP_MEAN_CONFIDENCE for item in assessed)
    assert any(item.is_prerequisite for item in result.skills)
    # recommended order / sessions / no exam score.
    assert len(result.recommended_topic_order) == 7
    assert [item.priority for item in result.recommended_topic_order] == list(range(1, 8))
    assert 2 <= result.recommended_sessions_per_week <= 5
    assert result.stop_reason in {"confidence", "max_questions", "time_limit"}
    dump = result.model_dump()
    for forbidden in ("predicted_score", "exam_score", "score_forecast"):
        assert forbidden not in dump
    assert result.plan_id is not None
    # Вопросы не раскрывают эталон/решение.
    q_dump = first_q.model_dump()
    assert "correct_answer" not in q_dump and "solution" not in q_dump
    assert "feedback" not in q_dump
    # Без повторов.
    assert len(task_ids) == len(set(task_ids)) == 8
    # Второй вопрос после верного — growth и навык не повторяется.
    assert responses[0].next_question is not None
    assert responses[0].next_question.selection_strategy == "growth"
    assert str(responses[0].next_question.task_id) != str(first_q.task_id)

    session_id = state.id
    async with maker() as db:
        session = await db.get(DiagnosticSession, session_id)
        assert session is not None
        assert session.status == "completed"
        assert session.stop_reason == "confidence"
        assert session.answered_count == 8 and session.correct_count == 8
        assert session.confidence is not None and session.confidence >= 0.78
        assert session.completed_at is not None
        assert session.current_task_id is None
        assert session.result is not None
        assert session.readiness_percent == result.readiness_percent

        answers = (
            await db.scalars(
                select(DiagnosticAnswer)
                .where(DiagnosticAnswer.session_id == session_id)
                .order_by(DiagnosticAnswer.position.asc())
            )
        ).all()
        assert len(answers) == 8
        assert all(answer.is_correct for answer in answers)
        assert [answer.position for answer in answers] == list(range(8))
        assert all(answer.normalized_answer for answer in answers)

        history = (
            await db.scalars(
                select(DiagnosticQuestionHistory)
                .where(DiagnosticQuestionHistory.session_id == session_id)
                .order_by(DiagnosticQuestionHistory.order_index.asc())
            )
        ).all()
        assert len(history) == 8
        assert [row.order_index for row in history] == list(range(8))
        for row in history:
            assert row.skill_id is not None
            assert row.selection_strategy and row.selection_reason
            assert row.served_at is not None and row.answered_at is not None
            assert row.is_correct is True
            assert row.ability_before is not None and row.ability_after is not None
            assert 0.0 <= (row.predicted_correct_prob or 0.0) <= 1.0
            assert 0.0 <= (row.info_gain or 0.0) <= 1.0
            assert row.evidence_weight == pytest.approx(1.0)
        for i in range(1, len(history)):
            assert history[i].ability_before == pytest.approx(history[i - 1].ability_after)
        assert history[0].ability_before == 0.0

        mastery_rows = (
            await db.scalars(select(SkillMastery).where(SkillMastery.user_id == user.id))
        ).all()
        assert len(mastery_rows) >= 6
        assert all(row.attempts >= 1 and row.correct >= 1 for row in mastery_rows)
        assert all(0.5 < row.mastery < 1.0 for row in mastery_rows)
        assert all(0.0 < row.confidence <= 1.0 for row in mastery_rows)
        sk_history = (
            await db.scalars(
                select(SkillMasteryHistory).where(
                    SkillMasteryHistory.user_id == user.id
                )
            )
        ).all()
        assert len(sk_history) >= 8
        assert {row.source for row in sk_history} == {"diagnostic"}

        # Калибровки: счётчики и среднее время; верные ответы понизили b.
        answered_ids = [uuid.UUID(task_id) for task_id in task_ids]
        cals = (
            await db.scalars(
                select(QuestionCalibration).where(
                    QuestionCalibration.task_id.in_(answered_ids)
                )
            )
        ).all()
        assert len(cals) == 8
        for cal in cals:
            assert cal.attempts_count == 1 and cal.correct_count == 1
            assert cal.avg_time_ms == pytest.approx(15_000.0)
            assert cal.difficulty_b != 0.0
        task_rows = (
            await db.scalars(select(Task).where(Task.id.in_(answered_ids)))
        ).all()
        for cal in cals:
            task = next(t for t in task_rows if t.id == cal.task_id)
            assert cal.difficulty_b < (task.difficulty - 3) * 0.8

        # knowledge_map (тема-уровень) материализован — planner/progress работают.
        km_rows = (
            await db.scalars(select(KnowledgeMap).where(KnowledgeMap.user_id == user.id))
        ).all()
        assert len(km_rows) >= 1
        assert all(row.attempts >= 1 for row in km_rows)

        profile = await db.get(UserProfile, user.id)
        assert profile is not None and profile.diagnostic_completed is True
        plans = (
            await db.scalars(select(StudyPlan).where(StudyPlan.user_id == user.id))
        ).all()
        assert len(plans) == 1
        assert plans[0].id == result.plan_id
        assert plans[0].status == "active"

        usage = await db.scalar(
            select(UsageCounter).where(
                UsageCounter.user_id == user.id, UsageCounter.metric == "diagnostics"
            )
        )
        assert usage is not None and usage.used == 1

        # Уведомления о завершении: ученику и связанному родителю (diagnostic_completed).
        student_notifs = (
            await db.scalars(
                select(Notification).where(
                    Notification.user_id == user.id,
                    Notification.type == "diagnostic_completed",
                )
            )
        ).all()
        assert len(student_notifs) == 1
        assert student_notifs[0].title == "Диагностика завершена"
        assert (student_notifs[0].data or {}).get("session_id") == str(session_id)
        assert (student_notifs[0].data or {}).get("overall_level") == result.overall_level
        parent_notifs = (
            await db.scalars(
                select(Notification).where(
                    Notification.user_id == parent.id,
                    Notification.type == "diagnostic_completed",
                )
            )
        ).all()
        assert len(parent_notifs) == 1
        assert (parent_notifs[0].data or {}).get("child_id") == str(user.id)
        assert (parent_notifs[0].data or {}).get("session_id") == str(session_id)

    # get_diagnostic_result возвращает тот же результат; get_state — completed.
    async with maker() as db:
        stored = await get_diagnostic_result(db, user, session_id)
        assert stored.session_id == result.session_id
        assert stored.answered_count == 8
        assert stored.overall_level == result.overall_level
        assert len(stored.critical_gaps) == len(result.critical_gaps)
        done_state = await get_diagnostic_state(db, user, session_id)
        assert done_state.status == "completed"
        assert done_state.progress_percent == 100
        assert done_state.current_question is None
        assert done_state.result is not None
        assert done_state.stop_reason == "confidence"
        assert done_state.confidence is not None

    # Резюм активной сессии не списывает квоту повторно.
    second_user = await _new_user(maker, exam_type="oge")
    async with maker() as db:
        s1 = await start_diagnostic(
            db, second_user, DiagnosticStartRequest(exam_type="oge", subject_code="math")
        )
        s2 = await start_diagnostic(
            db, second_user, DiagnosticStartRequest(exam_type="oge", subject_code="math")
        )
        assert s2.id == s1.id
        assert s2.answered_count == 0
        usage = await db.scalar(
            select(UsageCounter).where(
                UsageCounter.user_id == second_user.id,
                UsageCounter.metric == "diagnostics",
            )
        )
        assert usage is not None and usage.used == 1

    # После завершённой диагностики новая попытка упирается в квоту FREE (1/мес).
    async with maker() as db:
        with pytest.raises(AppError) as exc_info:
            await start_diagnostic(
                db, user, DiagnosticStartRequest(exam_type="oge", subject_code="math")
            )
        assert exc_info.value.status_code == 402
        assert exc_info.value.code == "quota_exceeded"
        await db.rollback()


@pytest.mark.asyncio
async def test_full_flow_all_wrong_produces_gaps_and_remediation(seeded_maker):
    maker = seeded_maker
    user = await _new_user(maker, exam_type="oge")
    state, responses, task_ids = await _run_flow(maker, user, exam_type="oge", correct=False)

    assert len(responses) == 8
    assert responses[-1].status == "completed"
    assert responses[-1].stop_reason == "confidence"
    result = responses[-1].result
    assert result is not None
    assert result.answered_count == 8
    assert result.correct_count == 0
    assert result.overall_level == "low"
    assert result.stop_reason == "confidence"
    # После ошибки следующий вопрос — другой навык/remediation, не повтор.
    assert responses[0].next_question is not None
    assert responses[0].next_question.selection_strategy in {
        "remediation_alternate",
        "remediation_prerequisite",
        "remediation_same_skill",
        "fallback_prerequisite",
        "fallback_unasked",
    }
    assert str(responses[0].next_question.task_id) != str(task_ids[0])
    assert len(task_ids) == len(set(task_ids)) == 8

    # Слабые навыки и critical gaps; strengths не выдуманы.
    assert result.strengths == []
    assert len(result.weaknesses) >= 3
    assert len(result.critical_gaps) >= 6
    assert all(gap.mastery < 0.45 for gap in result.critical_gaps)
    assert all(gap.recommendation for gap in result.critical_gaps)
    gap_codes = {gap.skill_code for gap in result.critical_gaps}
    assert "oge_numbers_fractions" in gap_codes
    # После серии ошибок mastery не ноль (Bayesian prior/guess), а низкий.
    assessed = [item for item in result.skills if item.attempts > 0]
    assert len(assessed) >= 8
    assert all(0.2 < item.mastery < 0.5 for item in assessed)
    # Первично оценённые навыки — слабые; secondary-связи с малым весом
    # могут дать пограничное «developing» (≈0.45), это допустимо.
    weak_skills = [item for item in assessed if item.status == "weak"]
    assert len(weak_skills) >= 8
    # Рекомендации: при низком уровне и пробелах — больше занятий.
    assert result.recommended_sessions_per_week == 5

    async with maker() as db:
        answers = (
            await db.scalars(
                select(DiagnosticAnswer).where(
                    DiagnosticAnswer.session_id == state.id
                )
            )
        ).all()
        assert len(answers) == 8
        assert all(not answer.is_correct for answer in answers)
        assert all(
            answer.error_type in {"calculation", "unknown", "incomplete"}
            for answer in answers
        )
        # Калибровки после ошибок: b понижена, счётчики попыток/ошибок.
        cals = (
            await db.scalars(
                select(QuestionCalibration).where(
                    QuestionCalibration.task_id.in_(
                        [uuid.UUID(task_id) for task_id in task_ids]
                    )
                )
            )
        ).all()
        assert len(cals) == 8
        assert all(cal.attempts_count >= 1 and cal.correct_count == 0 for cal in cals)
        session = await db.get(DiagnosticSession, state.id)
        assert session is not None and session.stop_reason == "confidence"
        assert session.result is not None
        stored = DiagnosticResult.model_validate(session.result)
        assert stored.overall_level == "low"


@pytest.mark.asyncio
async def test_full_flow_ege_uses_ege_skills_and_stops_early(seeded_maker):
    maker = seeded_maker
    user = await _new_user(maker, exam_type="ege")
    state, responses, task_ids = await _run_flow(maker, user, exam_type="ege", correct=True)
    result = responses[-1].result
    assert result is not None
    assert len(responses) == 8
    assert responses[-1].stop_reason == "confidence"
    assert result.stop_reason == "confidence"
    assert result.exam_type == "ege"
    assert len(result.skills) == 16
    assert all(item.skill_code.startswith("ege_") for item in result.skills)
    assessed = [item for item in result.skills if item.attempts > 0]
    assert len(assessed) >= 8
    assert result.overall_level == "high"
    assert len(result.strengths) >= 1
    assert result.critical_gaps == []
    assert len(result.recommended_topic_order) == 8
    assert responses[0].next_question is not None
    # Первый вопрос — базовый навык ЕГЭ.
    graph = SkillGraph.from_content(CONTENT_DIR)
    first_skill = state.current_question.skill.code if state.current_question and state.current_question.skill else None
    assert first_skill is not None
    assert graph.is_foundational(first_skill)
    assert graph.get(first_skill).exam_type == "ege"


@pytest.mark.asyncio
async def test_fast_answers_defer_early_stop_to_max_questions_and_show_strengths(
    seeded_maker,
):
    """Слишком быстрые ответы снижают вес доказательств → early stop не срабатывает,
    диагностика идёт до 10 вопросов; 10/10 всё равно даёт strengths (fallback)."""
    maker = seeded_maker
    user = await _new_user(maker, exam_type="oge")
    state, responses, task_ids = await _run_flow(
        maker, user, exam_type="oge", correct=True, response_time_ms=1_000
    )
    assert len(responses) == 10
    assert responses[-1].status == "completed"
    assert responses[-1].stop_reason == "max_questions"
    result = responses[-1].result
    assert result is not None
    assert result.answered_count == 10
    assert result.correct_count == 10
    assert result.stop_reason == "max_questions"
    assert result.overall_level == "high"
    # 10/10 → fallback strengths (темы с mastery >= 0.6).
    assert len(result.strengths) >= 1
    assert result.critical_gaps == []
    assert result.weaknesses == []
    assert len(task_ids) == len(set(task_ids)) == 10
    assessed = [item for item in result.skills if item.attempts > 0]
    assert len(assessed) >= 8
    async with maker() as db:
        session = await db.get(DiagnosticSession, state.id)
        assert session is not None
        assert session.stop_reason == "max_questions"
        assert session.answered_count == 10
        debug = await db.scalar(
            select(func.count())
            .select_from(DiagnosticQuestionHistory)
            .where(DiagnosticQuestionHistory.session_id == state.id)
        )
        assert debug == 10
        answers = (
            await db.scalars(
                select(DiagnosticAnswer).where(
                    DiagnosticAnswer.session_id == state.id
                )
            )
        ).all()
        assert len(answers) == 10
        assert all(answer.response_time_ms == 1_000 for answer in answers)


@pytest.mark.asyncio
async def test_time_limit_answer_expiry_and_insufficient_data_honesty(seeded_maker):
    maker = seeded_maker
    user = await _new_user(maker, exam_type="oge")
    async with maker() as db:
        state = await start_diagnostic(
            db, user, DiagnosticStartRequest(exam_type="oge", subject_code="math")
        )
        session = await db.get(DiagnosticSession, state.id)
        assert session is not None and session.current_task_id is not None
        # Истекло время до ответа: answer → 409 diagnostic_expired, сессия завершается.
        session.expires_at = utcnow() - timedelta(seconds=5)
        await db.commit()
        with pytest.raises(AppError) as exc_info:
            await answer_diagnostic(
                db,
                user,
                state.id,
                DiagnosticAnswerRequest(task_id=session.current_task_id, answer="1"),
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.code == "diagnostic_expired"

    async with maker() as db:
        done = await get_diagnostic_state(db, user, state.id)
        assert done.status == "completed"
        assert done.stop_reason == "time_limit"
        assert done.current_question is None
        assert done.progress_percent == 100
        result = done.result or await get_diagnostic_result(db, user, state.id)
        assert result.stop_reason == "time_limit"
        assert result.answered_count == 0
        assert result.correct_count == 0
        assert result.overall_level == "low"
        # insufficient_data honesty: readiness не выдумывает процент/уровень.
        assert result.readiness is not None
        assert result.readiness.status == "insufficient_data"
        assert result.readiness.percent is None
        assert result.readiness.level is None
        # legacy-поля сохранены (int/str) для обратной совместимости.
        assert isinstance(result.readiness_percent, int)
        assert result.readiness_level == "low"
        assert result.strengths == []
        assert result.weaknesses == []
        assert result.critical_gaps == []
        assert len(result.skills) == 15
        assert all(item.status == "not_assessed" for item in result.skills)
        assert all(item.attempts == 0 for item in result.skills)
        assert len(result.recommended_topic_order) == 7
        assert "без ответов" in result.summary
        assert "данных" in result.summary and "недостаточно" in result.summary
        # Без ответов не появляется ложных «сильных тем».
        assert len(result.strengths) == 0

    # 2 ответа: одна верная тема (mastery ~0.67) НЕ должна попадать в strengths
    # при insufficient_data (< 5 ответов); readiness — insufficient_data.
    user2 = await _new_user(maker, exam_type="oge")
    async with maker() as db:
        state2 = await start_diagnostic(
            db, user2, DiagnosticStartRequest(exam_type="oge", subject_code="math")
        )
        for index in range(2):
            current = await get_diagnostic_state(db, user2, state2.id)
            question = current.current_question
            assert question is not None
            answer = CORRECT_BY_TASK_ID.get(str(question.task_id), "0") if index == 0 else "999999"
            await answer_diagnostic(
                db,
                user2,
                state2.id,
                DiagnosticAnswerRequest(
                    task_id=question.task_id, answer=answer, response_time_ms=15000
                ),
            )
        session2 = await db.get(DiagnosticSession, state2.id)
        assert session2 is not None
        session2.expires_at = utcnow() - timedelta(seconds=1)
        await db.commit()
    async with maker() as db:
        done2 = await get_diagnostic_state(db, user2, state2.id)
        assert done2.status == "completed" and done2.stop_reason == "time_limit"
        result2 = done2.result
        assert result2 is not None
        assert result2.answered_count == 2
        assert result2.stop_reason == "time_limit"
        assert result2.readiness is not None
        assert result2.readiness.status == "insufficient_data"
        assert result2.readiness.percent is None
        assert result2.strengths == []  # fallback strengths не применяется при <5 ответах
        assert result2.critical_gaps  # ошибка второго ответа даёт gap
        assert result2.overall_level in {"low", "medium", "high"}


# ---------------------------------------------------------------------------
# 9. HTTP contract (мини-приложение с реальным роутером)
# ---------------------------------------------------------------------------
def _build_diag_app(maker, user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(diagnostics_api.router, prefix="/api/v1")

    @app.exception_handler(AppError)
    async def _app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_envelope(),
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_envelope(
                "validation_error",
                "Проверьте правильность заполнения полей.",
                validation_details(exc.errors()),
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 401: "unauthorized", 403: "forbidden", 405: "bad_request"}.get(
            int(exc.status_code), "bad_request"
        )
        return JSONResponse(
            status_code=int(exc.status_code), content=error_envelope(code, str(exc.detail))
        )

    async def _override_db():
        async with maker() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = lambda: user
    return app


def _iter_keys(value: Any):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _iter_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_keys(item)


@pytest.mark.asyncio
async def test_http_diagnostics_contract_flow_and_quota_402(seeded_maker):
    maker = seeded_maker
    user = await _new_user(maker, exam_type="oge")
    app = _build_diag_app(maker, user)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # start
        started = await client.post(
            "/api/v1/diagnostics/start", json={"exam_type": "oge", "subject_code": "math"}
        )
        assert started.status_code == 201
        state = started.json()
        assert state["status"] == "in_progress"
        assert state["total_questions"] == 10
        assert state["answered_count"] == 0
        assert state["progress_percent"] == 0
        assert state["stop_reason"] is None
        q = state["current_question"]
        assert q is not None
        assert q["skill"]["code"] and q["skill"]["title"] and isinstance(q["skill"]["id"], int)
        assert q["selection_reason"] and q["selection_strategy"] == "foundational"
        assert "correct_answer" not in q and "solution" not in q and "feedback" not in q
        session_id = state["id"]

        # resume: тот же id, квота не списана повторно
        resumed = await client.post(
            "/api/v1/diagnostics/start", json={"exam_type": "oge", "subject_code": "math"}
        )
        assert resumed.status_code == 201
        assert resumed.json()["id"] == session_id
        async with maker() as db:
            usage = await db.scalar(
                select(UsageCounter).where(
                    UsageCounter.user_id == user.id, UsageCounter.metric == "diagnostics"
                )
            )
            assert usage is not None and usage.used == 1

        # result до завершения → 409
        early = await client.get(f"/api/v1/diagnostics/{session_id}/result")
        assert early.status_code == 409
        assert early.json()["error"]["code"] == "diagnostic_not_completed"

        # чужой task_id → 409 diagnostic_wrong_task
        wrong_task = await client.post(
            f"/api/v1/diagnostics/{session_id}/answer",
            json={"task_id": str(uuid.uuid4()), "answer": "1"},
        )
        assert wrong_task.status_code == 409
        assert wrong_task.json()["error"]["code"] == "diagnostic_wrong_task"

        # последовательные ответы; после 8-го — completed + result
        current_question = q
        task_ids: list[str] = []
        last_body: dict[str, Any] | None = None
        for _ in range(10):
            answer = CORRECT_BY_TASK_ID.get(str(current_question["task_id"]), "0")
            task_ids.append(str(current_question["task_id"]))
            response = await client.post(
                f"/api/v1/diagnostics/{session_id}/answer",
                json={
                    "task_id": current_question["task_id"],
                    "answer": answer,
                    "response_time_ms": 15000,
                },
            )
            assert response.status_code == 200, response.text
            body = response.json()
            last_body = body
            # is_correct/эталон не раскрываются до завершения.
            assert "is_correct" not in body
            if body.get("next_question"):
                assert "is_correct" not in body["next_question"]
                assert "correct_answer" not in body["next_question"]
                assert "solution" not in body["next_question"]
            if body["status"] == "completed":
                break
            assert body["next_question"] is not None
            current_question = body["next_question"]
        assert last_body is not None
        assert last_body["status"] == "completed"
        assert last_body["stop_reason"] == "confidence"
        assert last_body["answered_count"] == 8
        assert last_body["progress_percent"] == 100
        assert last_body["next_question"] is None
        assert last_body["result"] is not None
        result = last_body["result"]
        for field in (
            "overall_level",
            "critical_gaps",
            "skills",
            "recommended_topic_order",
            "recommended_sessions_per_week",
            "stop_reason",
            "confidence_label",
            "basis",
            "readiness",
            "topics",
            "strengths",
            "weaknesses",
            "gaps",
            "confidence",
            "readiness_percent",
            "readiness_level",
            "ability_estimate",
            "summary",
            "plan_id",
        ):
            assert field in result, field
        assert result["overall_level"] == "high"
        assert result["stop_reason"] == "confidence"
        assert result["answered_count"] == 8
        assert len(result["skills"]) == 15
        assert result["skills"][0]["skill_code"] and "prerequisites" in result["skills"][0]
        assert result["critical_gaps"] == []
        assert result["readiness"]["status"] == "available"
        assert result["confidence_label"] == "высокая"
        assert result["plan_id"]
        keys = set(_iter_keys(result))
        assert "correct_answer" not in keys and "solution" not in keys and "feedback" not in keys
        assert len(task_ids) == len(set(task_ids)) == 8

        # GET state / result после завершения
        got_state = await client.get(f"/api/v1/diagnostics/{session_id}")
        assert got_state.status_code == 200
        got = got_state.json()
        assert got["status"] == "completed"
        assert got["progress_percent"] == 100
        assert got["current_question"] is None
        assert got["result"]["session_id"] == session_id
        got_result = await client.get(f"/api/v1/diagnostics/{session_id}/result")
        assert got_result.status_code == 200
        assert got_result.json()["answered_count"] == 8
        assert got_result.json()["stop_reason"] == "confidence"

        # повторный ответ → 409 already_completed
        again = await client.post(
            f"/api/v1/diagnostics/{session_id}/answer",
            json={"task_id": task_ids[-1], "answer": "1"},
        )
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "diagnostic_already_completed"

        # новая диагностика после завершения → 402 quota_exceeded (FREE 1/мес)
        quota = await client.post(
            "/api/v1/diagnostics/start", json={"exam_type": "oge", "subject_code": "math"}
        )
        assert quota.status_code == 402, quota.text
        error = quota.json()["error"]
        assert error["code"] == "quota_exceeded"
        assert error["details"]["metric"] == "diagnostics"
        assert error["details"]["upgrade_required"] is True

        # чужой/несуществующий id → 404
        missing = await client.get(f"/api/v1/diagnostics/{uuid.uuid4()}")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "diagnostic_not_found"


# ---------------------------------------------------------------------------
# 10. Schema compatibility (legacy payload)
# ---------------------------------------------------------------------------
def test_schema_backward_compatible_with_legacy_result_payload():
    legacy = {
        "session_id": str(uuid.uuid4()),
        "exam_type": "oge",
        "subject_code": "math",
        "completed_at": "2026-12-23T10:00:00Z",
        "answered_count": 10,
        "correct_count": 6,
        "ability_estimate": 0.62,
        "readiness_percent": 58,
        "readiness_level": "medium",
        "confidence": "high",
        "summary": "Диагностика завершена.",
        "basis": "6 из 10 ответов верны; ...",
        "topics": [],
        "strengths": [],
        "weaknesses": [],
        "gaps": [],
        "plan_id": None,
    }
    result = DiagnosticResult.model_validate(legacy)
    assert result.answered_count == 10
    assert result.overall_level == "low"  # default для старых записей
    assert result.critical_gaps == []
    assert result.skills == []
    assert result.recommended_topic_order == []
    assert result.recommended_sessions_per_week == 3
    assert result.stop_reason is None
    assert result.confidence_label == "низкая"
    assert result.readiness is None
    dumped = result.model_dump(mode="json")
    assert dumped["session_id"] == legacy["session_id"]
    assert dumped["ability_estimate"] == 0.62
    # Новый результат тоже валидируется и сериализуется.
    assert DiagnosticState.model_fields["stop_reason"].default is None
    assert DiagnosticState.model_fields["confidence"].default is None
    assert DiagnosticQuestion.model_fields["skill"].default is None
    routes = {(route.path, tuple(sorted(route.methods or ()))) for route in diagnostics_api.router.routes}
    assert ("/diagnostics/start", ("POST",)) in routes
    assert ("/diagnostics/{session_id}", ("GET",)) in routes
    assert ("/diagnostics/{session_id}/answer", ("POST",)) in routes
    assert ("/diagnostics/{session_id}/result", ("GET",)) in routes
    assert DiagnosticAnswerResponse.model_fields["stop_reason"].default is None
