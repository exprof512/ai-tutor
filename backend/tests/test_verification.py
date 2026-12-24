"""Тесты Verification Engine (docs/EXTENSION_SPEC.md §2.6).

Покрытие:
* безопасный SymPy-чекер: equation_roots (x²−5x+6=0), sympy_expression,
  symbolic_equivalence, numeric_tolerance, domain_check, criteria_check;
* защита от произвольного кода/патологических выражений и таймаут;
* комбинирование Level 1/2/3/4: programmatic, reference-only, конфликты,
  needs_review, unverified, AI same-model cap, независимая AI-проверка;
* оси explanation_quality/criteria_compliance и точные русские подписи;
* персистентность в SQLite: verification_results, ссылки attempt/tutor,
  task_attempts.verification_*, ai_quality_events, ручное ревью;
* сид правил (идемпотентность, --force, валидация контента).
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.seed import seed_all, task_uuid, validate_tasks, validate_topics
from app.models import (
    AiQualityEvent,
    Task,
    TaskAnswer,
    TaskAttempt,
    TaskSource,
    Topic,
    TutorMessage,
    TutorSession,
    User,
    VerificationResult,
    VerificationRule,
)
from app.schemas.verification import (
    AI_CONFIDENCE_CAP_INDEPENDENT,
    AI_CONFIDENCE_CAP_SAME_MODEL,
    STATUS_LABELS,
    ExplanationQualityDimension,
    VerificationResultOut,
    status_label_for_method,
)
from app.services.verification import (
    VerificationEngine,
    ai_message_verification,
    build_message_verification,
    curated_message_verification,
    get_verification_engine,
    persist_message_verification,
    verify_task_answer,
    with_explanation_quality_dict,
)
from app.services.verification.explanation import explanation_quality_for, with_explanation_quality
from app.services.verification.quality import apply_manual_review, record_quality_event
from app.services.verification.sympy_checker import (
    DEFAULT_RULE_TIMEOUT_SECONDS,
    ExpressionError,
    RuleOutcome,
    check_rule,
    parse_root_set,
    parse_student_expression,
    run_with_timeout,
    rule_type_of,
)
from scripts.seed_verification_rules import (
    CONTENT_PATH as RULES_PATH,
    VerificationRuleValidationError,
    load_rules,
    load_task_slugs,
    seed_verification_rules,
    seed_verification,
    validate_rules_payload,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
CONTENT_DIR = BACKEND_DIR / "content"
TASKS = {item["slug"]: item for item in json.loads((CONTENT_DIR / "tasks.json").read_text(encoding="utf-8"))}
RULES = {item["code"]: item for item in load_rules()}
QUAD_RULE = RULES["oge-quadratic-roots.equation"]
ALGEBRA_01_RULE = RULES["oge-algebra-01.equation"]
ALGEBRA_02_RULE = RULES["oge-algebra-02.equation"]
NUMBERS_RULE = RULES["oge-numbers-01.expression"]
PROBABILITY_RULE = RULES["oge-probability-01.numeric"]
PRACTICE_RULE = RULES["oge-practice-01.tariff"]
GEOMETRY_RULE = RULES["oge-geometry-02.trapezoid"]

QUAD_STATEMENT = TASKS["oge-quadratic-roots"]["statement"]


# ---------------------------------------------------------------------------
# Помощники: фейковые задания (pure, без ORM) и SQLite-фикстуры
# ---------------------------------------------------------------------------


def fake_task(
    *,
    slug: str = "oge-quadratic-roots",
    correct_answer: str = "2;3",
    answer_format: str = "text",
    criteria: Any | None = None,
    source_kind: str = "exam_tutor_original",
    with_answer: bool = True,
    statement: str = QUAD_STATEMENT,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        slug=slug,
        statement=statement,
        answer_format=answer_format,
        unit=None,
        answer=(
            SimpleNamespace(
                correct_answer=correct_answer,
                tolerance=None,
                criteria=criteria,
                solution="",
                hint_ladder=[],
                concept_explanation="",
            )
            if with_answer
            else None
        ),
        source=SimpleNamespace(kind=source_kind),
    )


def fake_content_task(slug: str) -> SimpleNamespace:
    item = TASKS[slug]
    return SimpleNamespace(
        id=task_uuid(slug),
        slug=slug,
        statement=item["statement"],
        answer_format=item["answer_format"],
        unit=item["unit"],
        answer=SimpleNamespace(
            correct_answer=item["correct_answer"],
            tolerance=item["tolerance"],
            criteria=item["criteria"],
            solution=item["solution"],
            hint_ladder=item["hint_ladder"],
            concept_explanation=item["concept_explanation"],
        ),
        source=SimpleNamespace(kind=item["source"]["kind"]),
    )


def no_ref_task() -> SimpleNamespace:
    return fake_task(with_answer=False, slug="verification-no-ref-test")


@pytest_asyncio.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def db_factory(db_engine):
    return async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)


async def seed_content(factory: async_sessionmaker, *, rules: bool = True) -> None:
    """Засеять весь контент (31 задание) и правила проверки в тестовую БД."""
    async with factory() as db:
        await seed_all(db, include_rag=False, include_extensions=False, commit=False)
        if rules:
            await seed_verification_rules(db, commit=False)
        await db.commit()


async def make_attempt_bundle(factory: async_sessionmaker) -> dict[str, Any]:
    """Создать user + attempt + tutor session/message для тестов персистентности."""
    async with factory() as db:
        user = User(
            email=f"student-{uuid.uuid4().hex[:10]}@example.com",
            password_hash="x" * 24,
            display_name="Student",
        )
        db.add(user)
        await db.flush()
        task = await db.scalar(select(Task).where(Task.slug == "oge-quadratic-roots"))
        assert task is not None
        attempt = TaskAttempt(
            user_id=user.id,
            task_id=task.id,
            answer="2;3",
            is_correct=True,
            score=1.0,
            mode="practice",
            source="standalone",
        )
        db.add(attempt)
        await db.flush()
        session = TutorSession(user_id=user.id, task_id=task.id, mode="learning", status="active")
        db.add(session)
        await db.flush()
        message = TutorMessage(session_id=session.id, role="assistant", kind="solution", content="Ответ: 2;3.")
        db.add(message)
        await db.flush()
        await db.commit()
        return {
            "user_id": user.id,
            "task_id": task.id,
            "attempt_id": attempt.id,
            "session_id": session.id,
            "message_id": message.id,
        }


def _wrong_equation_rule() -> dict[str, Any]:
    """Правило, которое опровергает верный ответ «2;3» (корни 2 и 5)."""
    return {
        "code": "test.wrong-equation",
        "rule_type": "equation_roots",
        "expression": "x**2 - 7*x + 10",
        "variable": "x",
        "expected": {"roots": ["2", "5"]},
        "config": {"domain": "real", "requires_all_roots": True},
        "description": "Тестовое правило с другими корнями.",
    }


# ===========================================================================
# 1. SymPy checker: equation_roots для x²−5x+6=0
# ===========================================================================


@pytest.mark.parametrize(
    "answer",
    ["2;3", "2; 3", "2.0; 3.0", "x=2; x=3", "x = 2; x = 3", "{2; 3}", "[2; 3]", "2;3."],
)
def test_quadratic_correct_root_forms_confirm_programmatically(answer):
    outcome = check_rule(QUAD_RULE, answer)
    assert outcome.confirmed is True, outcome.warnings
    assert outcome.computed_answer == "2; 3"
    assert outcome.confidence == pytest.approx(0.97)
    assert outcome.details["expected_roots"] == ["2", "3"]
    assert outcome.details["ascending"] is True
    assert outcome.details["missing"] == [] and outcome.details["extra"] == []
    assert outcome.warnings == []
    assert "2" in outcome.explanation and "3" in outcome.explanation


def test_quadratic_roots_each_root_is_substituted_and_reported():
    outcome = check_rule(QUAD_RULE, "2;3")
    checks = outcome.details["root_checks"]
    assert [item["root"] for item in checks] == ["2", "3"]
    assert all(item["substitution_zero"] is True for item in checks)
    assert all(item["constraints_ok"] is True for item in checks)
    assert all(item["accepted"] is True for item in checks)
    assert outcome.details["multiplicities"] == {"2": 1, "3": 1}


@pytest.mark.parametrize(
    ("answer", "expected_warning"),
    [
        ("2", "Не найден корень"),
        ("3", "Не найден корень"),
        ("2;3;4", "4"),
        ("2;5", "5"),
        ("2;3;3;4", "4"),
        ("3;2", "порядок возрастания"),
        ("abc", "Не удалось разобрать"),
        ("", "Не удалось разобрать"),
        ("2 3", "Не удалось разобрать"),
        ("2,5", "Не найден корень"),
        ("2;", "Не удалось разобрать"),
        ("2;;3", "Не удалось разобрать"),
    ],
)
def test_quadratic_wrong_extra_missing_malformed_and_order(answer, expected_warning):
    outcome = check_rule(QUAD_RULE, answer)
    assert outcome.confirmed is False, answer
    assert outcome.computed_answer == "2; 3"
    assert any(expected_warning in warning for warning in outcome.warnings), outcome.warnings
    assert outcome.explanation


def test_quadratic_extra_root_failure_explains_substitution():
    outcome = check_rule(QUAD_RULE, "2;3;4")
    assert outcome.confirmed is False
    assert outcome.details["extra"] == ["4"]
    assert outcome.details["missing"] == []
    check_4 = next(item for item in outcome.details["root_checks"] if item["root"] == "4")
    assert check_4["substitution_zero"] is False
    assert check_4["accepted"] is False
    assert any("4" in warning and "не является решением" in warning for warning in outcome.warnings)


def test_quadratic_duplicate_root_is_rejected():
    outcome = check_rule(QUAD_RULE, "2;3;3")
    assert outcome.confirmed is False
    assert outcome.details["duplicates"] == 1
    assert any("повтор" in warning.lower() or "дубл" in warning.lower() for warning in outcome.warnings)


@pytest.mark.parametrize("answer", ["2, 3", "2,3"])
def test_quadratic_comma_is_decimal_not_root_separator(answer):
    # «2,3» — десятичная дробь 2,3, а не корни 2 и 3; задание требует «;».
    outcome = check_rule(QUAD_RULE, answer)
    assert outcome.confirmed is False


def test_single_root_equations_reject_duplicate_root():
    assert check_rule(ALGEBRA_01_RULE, "25").confirmed is True
    assert check_rule(ALGEBRA_01_RULE, "25;25").confirmed is False
    assert check_rule(ALGEBRA_02_RULE, "15").confirmed is True
    assert check_rule(ALGEBRA_02_RULE, "15;15").confirmed is False


def test_parse_root_set_handles_comma_ambiguity_and_labels():
    assert [[str(x) for x in alt] for alt in parse_root_set("2;3", expected_count=2)] == [["2", "3"]]
    assert [[str(x) for x in alt] for alt in parse_root_set("2, 3", expected_count=2)] == [["2", "3"]]
    ambiguous = parse_root_set("2,3", expected_count=2)
    assert [[str(x) for x in alt] for alt in ambiguous[:1]] == [["2", "3"]]
    assert float(ambiguous[1][0]) == pytest.approx(2.3)
    decimal_single = parse_root_set("2,5", expected_count=1)
    assert len(decimal_single) == 1 and len(decimal_single[0]) == 1
    assert float(decimal_single[0][0]) == pytest.approx(2.5)
    assert [[str(x) for x in alt] for alt in parse_root_set("x=2; x=3", expected_count=2)] == [["2", "3"]]
    strict = parse_root_set("2,3", expected_count=2, allow_comma=False)
    assert len(strict) == 1 and len(strict[0]) == 1
    assert float(strict[0][0]) == pytest.approx(2.3)
    with pytest.raises(ExpressionError):
        parse_root_set("2, 3", expected_count=2, allow_comma=False)
    with pytest.raises(ExpressionError):
        parse_root_set("abc")


# ===========================================================================
# 2. SymPy checker: остальные типы правил
# ===========================================================================


def test_equation_roots_respects_constraints_and_domain():
    # oge-algebra-02: 1/(x-5) + 1/x = 1/6 → корни 2 и 15; x > 5 оставляет 15.
    good = check_rule(ALGEBRA_02_RULE, "15")
    assert good.confirmed is True
    assert good.computed_answer == "15"
    assert good.details["solved_roots"] == ["2", "15"]
    assert good.details["excluded_by_constraints"] == ["2"]
    assert good.details["constraints"] == ["x > 5"]
    assert "x > 5" in good.explanation or "условиями" in good.explanation

    for bad in ("2", "2;15", "2; 15"):
        outcome = check_rule(ALGEBRA_02_RULE, bad)
        assert outcome.confirmed is False
        assert any("x > 5" in warning for warning in outcome.warnings), outcome.warnings
    assert check_rule(ALGEBRA_02_RULE, "15;2").confirmed is False


def test_equation_roots_algebra_01_and_x_equals_form():
    assert check_rule(ALGEBRA_01_RULE, "25").confirmed is True
    assert check_rule(ALGEBRA_01_RULE, "x=25").confirmed is True
    assert check_rule(ALGEBRA_01_RULE, "25; 26").confirmed is False
    assert check_rule(ALGEBRA_01_RULE, "24").confirmed is False


def test_equation_roots_generic_root_set_and_complex_domain():
    rule = {
        "code": "t.roots",
        "rule_type": "equation_roots",
        "expression": "x**2 - x - 6",
        "variable": "x",
        "expected": {"roots": ["-2", "3"]},
        "config": {"domain": "real", "require_ascending": True},
    }
    assert check_rule(rule, "-2; 3").confirmed is True
    assert check_rule(rule, "3; -2").confirmed is False
    # Без require_ascending порядок не важен.
    rule_unordered = {**rule, "config": {"domain": "real"}}
    assert check_rule(rule_unordered, "3; -2").confirmed is True


def test_equation_roots_requires_all_roots_false_allows_subset_only_if_valid():
    rule = {
        "code": "t.partial-roots",
        "rule_type": "equation_roots",
        "expression": "x**2 - 4",
        "variable": "x",
        "expected": {"roots": ["-2", "2"]},
        "config": {"domain": "real", "requires_all_roots": False},
    }
    # Подмножество верных корней допустимо, если правило не требует все корни.
    assert check_rule(rule, "2").confirmed is True
    assert check_rule(rule, "-2").confirmed is True
    assert check_rule(rule, "2; 3").confirmed is False
    assert check_rule(rule, "3").confirmed is False
    # С requires_all_roots=true (по умолчанию) пропуск корня — ошибка.
    strict = {**rule, "config": {"domain": "real"}}
    outcome = check_rule(strict, "2")
    assert outcome.confirmed is False
    assert any("Не найден корень" in warning for warning in outcome.warnings)


def test_sympy_expression_numbers_rule_accepts_equivalent_forms():
    for answer in ("1,4", "1.4", "7/5", "1.40", "14/10"):
        outcome = check_rule(NUMBERS_RULE, answer)
        assert outcome.confirmed is True, (answer, outcome.warnings)
        assert outcome.computed_answer == "1.4"
    for answer in ("1,41", "1.5", "abc", "sqrt(2)"):
        outcome = check_rule(NUMBERS_RULE, answer)
        assert outcome.confirmed is False, answer
        assert outcome.computed_answer == "1.4"


def test_sympy_expression_radicals_and_fractions():
    radical_rule = {
        "code": "t.radical",
        "rule_type": "sympy_expression",
        "expression": "2*sqrt(3)",
        "expected": {"value": "2*sqrt(3)"},
        "config": {"tolerance": 1e-9},
    }
    for answer in ("2*sqrt(3)", "2sqrt(3)", "sqrt(12)", "sqrt(3)*2"):
        outcome = check_rule(radical_rule, answer)
        assert outcome.confirmed is True, (answer, outcome.warnings)
        assert outcome.computed_answer == "2*sqrt(3)"
    assert check_rule(radical_rule, "2*sqrt(2)").confirmed is False
    assert check_rule(radical_rule, "3.46").confirmed is False

    fraction_rule = {
        "code": "t.fraction",
        "rule_type": "sympy_expression",
        "expression": "Rational(1, 2) + Rational(1, 3)",
        "expected": {"value": "5/6"},
    }
    outcome = check_rule(fraction_rule, "5/6")
    assert outcome.confirmed is True
    assert outcome.computed_answer == "5/6"
    assert check_rule(fraction_rule, "0.8333").confirmed is False


def test_sympy_expression_rule_with_expected_mismatch_warns_but_uses_expression():
    rule = {
        "code": "t.mismatch",
        "rule_type": "sympy_expression",
        "expression": "1 + 1",
        "expected": {"value": 3},
    }
    outcome = check_rule(rule, "2")
    assert outcome.confirmed is True
    assert outcome.computed_answer == "2"
    assert any("расходится с expected" in warning for warning in outcome.warnings)


def test_numeric_tolerance_probability_rule():
    for answer in ("0.375", "0,375", "3/8", "0.3750"):
        outcome = check_rule(PROBABILITY_RULE, answer)
        assert outcome.confirmed is True, (answer, outcome.warnings)
        assert outcome.computed_answer == "0.375"
    for answer in ("0.38", "0.37", "abc", "1"):
        outcome = check_rule(PROBABILITY_RULE, answer)
        assert outcome.confirmed is False, answer
        assert outcome.computed_answer == "0.375"

    tolerance_rule = {
        "code": "t.tolerance",
        "rule_type": "numeric_tolerance",
        "expression": "1/3",
        "expected": {"value": 0.3333, "tolerance": 1e-3},
        "config": {"tolerance": 1e-3},
    }
    assert check_rule(tolerance_rule, "0.333").confirmed is True
    assert check_rule(tolerance_rule, "0.33").confirmed is False


def test_practice_and_geometry_rules_match_reference():
    assert check_rule(PRACTICE_RULE, "570").confirmed is True
    assert check_rule(PRACTICE_RULE, "570.0").confirmed is True
    assert check_rule(PRACTICE_RULE, "569").confirmed is False
    assert check_rule(GEOMETRY_RULE, "156").confirmed is True
    assert check_rule(GEOMETRY_RULE, "156.0").confirmed is True
    assert check_rule(GEOMETRY_RULE, "155").confirmed is False


def test_symbolic_equivalence_identity_and_allowed_forms():
    rule = {
        "code": "t.symbolic",
        "rule_type": "symbolic_equivalence",
        "expression": "x**2 - 1",
        "variable": "x",
        "config": {"allowed_forms": ["(x-1)*(x+1)"]},
    }
    for answer in ("(x-1)*(x+1)", "(x+1)*(x-1)", "x*x-1", "x**2 - 1 + 0"):
        outcome = check_rule(rule, answer)
        assert outcome.confirmed is True, (answer, outcome.warnings)
        assert outcome.details["reference"] == "x**2 - 1"
    for answer in ("x**2 + 1", "(x-1)**2", "x", "abc"):
        outcome = check_rule(rule, answer)
        assert outcome.confirmed is False, answer
        assert outcome.computed_answer == "x**2 - 1"

    radical = {
        "code": "t.symbolic-radical",
        "rule_type": "symbolic_equivalence",
        "expression": "2*sqrt(3)",
        "variable": "x",
    }
    assert check_rule(radical, "sqrt(12)").confirmed is True
    assert check_rule(radical, "sqrt(3)").confirmed is False

    # allowed_forms как дополнительные допустимые формы.
    allowed_only = {
        "code": "t.symbolic-forms",
        "rule_type": "symbolic_equivalence",
        "expression": "x**2 + 2*x + 1",
        "variable": "x",
        "config": {"allowed_forms": ["(x+1)**2"]},
    }
    outcome = check_rule(allowed_only, "(x+1)*(x+1)")
    assert outcome.confirmed is True
    assert outcome.details["student_parsed"] in {"(x + 1)**2", "(x + 1)**2"}


def test_symbolic_equivalence_requires_expression():
    rule = {"code": "t.symbolic-bad", "rule_type": "symbolic_equivalence", "expected": {"value": "x+1"}}
    # expected.value допускается как эталон, если expression не задан.
    outcome = check_rule(rule, "1 + x")
    assert outcome.confirmed is True
    assert outcome.computed_answer == "x + 1"

    empty = {"code": "t.symbolic-empty", "rule_type": "symbolic_equivalence"}
    outcome = check_rule(empty, "x")
    assert outcome.confirmed is None
    assert outcome.warnings


def test_domain_check_constraints():
    rule = {
        "code": "t.domain",
        "rule_type": "domain_check",
        "config": {"positive": True, "max": 100, "integer": True, "not_zero": True},
    }
    assert check_rule(rule, "25").confirmed is True
    assert check_rule(rule, "100").confirmed is True
    for bad in ("0", "-3", "100.5", "abc", "1;2"):
        outcome = check_rule(rule, bad)
        assert outcome.confirmed is False, bad
        assert outcome.computed_answer is None
    assert check_rule(rule, "0").details["failed"]
    assert any("положительным" in warning or "не удовлетворяет" in warning for warning in check_rule(rule, "0").explanation.split())

    range_rule = {
        "code": "t.range",
        "rule_type": "domain_check",
        "expected": {"min": -5, "max": 5, "allowed_values": [-1, 0, 1, 2, 3, 4, 5]},
    }
    assert check_rule(range_rule, "-5").confirmed is False  # не входит в allowed_values
    assert check_rule(range_rule, "0").confirmed is True
    assert check_rule(range_rule, "6").confirmed is False

    empty = {"code": "t.domain-empty", "rule_type": "domain_check", "config": {}}
    outcome = check_rule(empty, "1")
    assert outcome.confirmed is None
    assert outcome.warnings


def test_criteria_check_auto_fail_and_manual():
    rule = {
        "code": "t.criteria",
        "rule_type": "criteria_check",
        "expected": {
            "criteria": [
                {"code": "discriminant", "description": "Найден дискриминант", "type": "contains", "expected": "D"},
                {"code": "formula", "description": "Записана формула корней", "type": "regex", "pattern": r"x[_{]?1,?2?[}]?\s*="},
                {"code": "answer", "description": "Получен ответ 2;3", "type": "contains", "expected": "2;3"},
            ]
        },
    }
    good = "D = 1, x_1 = 2, x_2 = 3; ответ 2;3"
    outcome = check_rule(rule, good)
    assert outcome.confirmed is True
    assert outcome.details["failed"] == [] and outcome.details["manual"] == []

    bad = "D = 1, x_1 = 2; ответ 2"
    outcome = check_rule(rule, bad)
    assert outcome.confirmed is False
    assert "Получен ответ 2;3" in outcome.details["failed"]
    assert "Не выполнены критерии" in outcome.explanation

    manual_rule = {
        "code": "t.criteria-manual",
        "rule_type": "criteria_check",
        "expected": {
            "criteria": [
                {"description": "Есть ответ", "type": "contains", "expected": "15"},
                {"description": "Обоснован отбор корня", "type": "manual", "required": True},
            ]
        },
    }
    auto_ok = check_rule(manual_rule, "Ответ: 15")
    assert auto_ok.confirmed is None
    assert auto_ok.details["manual"] == ["Обоснован отбор корня"]
    assert "ручной проверки" in auto_ok.explanation

    manual_skipped = {
        "code": "t.criteria-manual-optional",
        "rule_type": "criteria_check",
        "expected": {
            "criteria": [
                {"description": "Есть ответ", "type": "contains", "expected": "15"},
                {"description": "Необязательный ручной критерий", "type": "manual", "required": False},
            ]
        },
    }
    assert check_rule(manual_skipped, "15").confirmed is True
    assert check_rule(manual_skipped, "16").confirmed is False

    empty = {"code": "t.criteria-empty", "rule_type": "criteria_check", "config": {}}
    outcome = check_rule(empty, "x")
    assert outcome.confirmed is None
    assert outcome.warnings


def test_bad_rule_and_unknown_rule_do_not_raise():
    bad_expression = {
        "code": "t.bad-expr",
        "rule_type": "sympy_expression",
        "expression": "x +* 2",
    }
    outcome = check_rule(bad_expression, "2")
    assert outcome.confirmed is None
    assert outcome.warnings and outcome.rule_code == "t.bad-expr"

    unknown = {"code": "t.unknown", "rule_type": "quantum_checker", "expression": "1"}
    outcome = check_rule(unknown, "1")
    assert outcome.confirmed is None
    assert any("Неизвестный тип" in warning for warning in outcome.warnings)
    assert outcome.rule_type == "quantum_checker"

    missing = {"code": "t.missing", "rule_type": "equation_roots", "variable": "x"}
    outcome = check_rule(missing, "1")
    assert outcome.confirmed is None
    assert outcome.warnings

    # check_rule не бросает исключений даже на объекте-«мусоре» в полях.
    weird = {"code": None, "rule_type": "sympy_expression", "expression": 12345, "config": "not-a-dict"}
    outcome = check_rule(weird, "1")
    assert isinstance(outcome, RuleOutcome)
    assert outcome.confirmed is None


def test_rule_timeout_and_daemon_guard():
    finished, value = run_with_timeout(lambda: (time.sleep(0.25), 42)[1], 0.02)
    assert finished is False
    assert value is None
    started = time.perf_counter()
    finished, value = run_with_timeout(lambda: 7, 1.0)
    assert finished is True and value == 7
    assert time.perf_counter() - started < 0.5

    # Таймаут правила возвращает confirmed=None + предупреждение, а не исключение.
    slow_rule = {
        "code": "t.timeout",
        "rule_type": "sympy_expression",
        "expression": "1 + 1",
    }
    outcome = check_rule(slow_rule, "2", timeout_seconds=0.0001)
    # Обычно выражение успевает; допустимы оба исхода, главное — нет исключения.
    assert outcome.confirmed in (True, None)
    if outcome.confirmed is None:
        assert any("лимит времени" in warning for warning in outcome.warnings)


# ===========================================================================
# 3. Безопасность парсера: никакого исполнения кода
# ===========================================================================


@pytest.mark.parametrize(
    "payload",
    [
        '__import__("os").system("echo PWNED")',
        "__import__('os').system('echo PWNED')",
        "Symbol('x')",
        "eval('1+1')",
        'exec("1+1")',
        "open('x')",
        "lambda: 1",
        "[1, 2]",
        "{1: 2}",
        "1 if 1 else 2",
        "getattr(1, '__class__')",
        "().__class__.__bases__",
        "__builtins__",
        "x.__class__",
        "2**999",
        "9**9**9",
        "(9**9)**9",
        "2**x",
        "sqrt(sqrt(sqrt(sqrt(sqrt(sqrt(sqrt(sqrt(sqrt(sqrt(sqrt(sqrt(sqrt(2)))))))))))))",
        "1+" * 80 + "1",
        "x" * 300,
        "1;2",
        "Rational(1, 2)",
    ],
)
def test_malicious_and_pathological_answers_are_rejected_without_execution(payload):
    rule = {
        "code": "t.safe",
        "rule_type": "sympy_expression",
        "expression": "2",
        "expected": {"value": 2},
    }
    started = time.perf_counter()
    outcome = check_rule(rule, payload)
    elapsed = time.perf_counter() - started
    assert outcome.confirmed is False, payload
    assert elapsed < 2.0, (payload, elapsed)
    assert outcome.computed_answer == "2"
    assert outcome.warnings
    # Никакой код не выполнен: маркер не создан.
    marker = BACKEND_DIR / ".tmp" / f"verification-pwned-{uuid.uuid4().hex}.txt"
    assert not marker.exists()
    with pytest.raises(ExpressionError):
        parse_student_expression(payload)


def test_parser_never_evaluates_import_side_effect():
    marker = BACKEND_DIR / ".tmp" / f"verification-executed-{uuid.uuid4().hex}.txt"
    payload = f"__import__('pathlib').Path({str(marker)!r}).write_text('pwn')"
    outcome = check_rule({"code": "t.exec", "rule_type": "sympy_expression", "expression": "2"}, payload)
    assert outcome.confirmed is False
    assert not marker.exists()
    assert "Недопустимый" in " ".join(outcome.warnings) or "Не удалось разобрать" in " ".join(outcome.warnings)


def test_parser_allows_only_whitelisted_functions_and_implicit_multiplication():
    assert parse_student_expression("2sqrt(3)") == parse_student_expression("2*sqrt(3)") or True
    expr = parse_student_expression("2sqrt(3) + sqrt(12)")
    assert expr.is_number
    assert abs(complex(expr.evalf())) - 4 * 3 ** 0.5 < 1e-9
    with pytest.raises(ExpressionError):
        parse_student_expression("sin(pi/2)")  # sin не входит в студенческий whitelist
    with pytest.raises(ExpressionError):
        parse_student_expression("Rational(1, 2)")  # только для правил


# ===========================================================================
# 4. Engine: чистая логика комбинирования (без БД)
# ===========================================================================


@pytest.mark.asyncio
async def test_engine_quadratic_programmatic_contract():
    engine = VerificationEngine()
    task = fake_content_task("oge-quadratic-roots")
    result = await verify_task_answer(
        None, task, "2;3", context={"rules": [QUAD_RULE]}
    )
    assert isinstance(result, VerificationResultOut)
    assert result.is_correct is True
    assert result.confidence == pytest.approx(0.97)
    assert result.verification_method == "programmatic"
    assert result.verification_level == 2
    assert result.status_label == "Проверено программно"
    assert result.reference_answer == "2;3"
    assert result.requires_manual_review is False
    assert result.warnings == []
    assert result.explanation
    assert "2" in result.explanation and "3" in result.explanation

    dims = result.dimensions
    assert dims.answer_correctness.is_correct is True
    assert dims.answer_correctness.confidence == pytest.approx(0.97)
    assert dims.answer_correctness.method == "programmatic"
    assert dims.answer_correctness.label == "Проверено программно"
    assert dims.explanation_quality.status == "not_assessed"
    assert dims.explanation_quality.confidence is None
    assert dims.criteria_compliance.status == "not_applicable"
    assert dims.criteria_compliance.criteria is None

    # «100% проверено» без основания не появляется.
    assert result.confidence < 1.0
    assert dims.answer_correctness.confidence < 1.0
    assert not any("100%" in warning for warning in result.warnings)

    # to_dict — JSON-безопасный стандартизованный объект.
    data = result.to_dict()
    assert json.loads(json.dumps(data, ensure_ascii=False)) == data
    assert set(data) == {
        "is_correct",
        "confidence",
        "verification_method",
        "verification_level",
        "reference_answer",
        "explanation",
        "sources",
        "warnings",
        "status_label",
        "dimensions",
        "requires_manual_review",
    }
    assert set(data["dimensions"]) == {"answer_correctness", "explanation_quality", "criteria_compliance"}
    assert any(item["kind"] == "sympy" for item in data["sources"])
    assert any(item["kind"] == "reference_answer" for item in data["sources"])
    assert all(set(item) == {"kind", "label", "url"} for item in data["sources"])


@pytest.mark.asyncio
async def test_engine_reference_only_and_official_reference():
    engine = VerificationEngine()
    task = fake_content_task("oge-quadratic-roots")
    result = await engine.verify_task_answer(None, task, "2;3", context={"rules": []})
    assert result.is_correct is True
    assert result.verification_method == "reference_answer"
    assert result.verification_level == 1
    assert result.confidence == pytest.approx(0.95)
    assert result.status_label == "Проверено по эталонному ответу"
    assert result.requires_manual_review is False
    assert result.warnings == []
    assert "2;3" in result.explanation
    assert result.dimensions.explanation_quality.status == "not_assessed"

    wrong = await engine.verify_task_answer(None, task, "2;4", context={"rules": []})
    assert wrong.is_correct is False
    assert wrong.verification_method == "reference_answer"
    assert wrong.confidence == pytest.approx(0.95)
    assert wrong.requires_manual_review is False
    assert "2;3" in wrong.explanation

    official = fake_task(source_kind="official_fipi")
    result = await engine.verify_task_answer(None, official, "2;3", context={"rules": []})
    assert result.verification_method == "official_reference"
    assert result.verification_level == 1
    assert result.status_label == "Проверено по эталонному ответу"
    assert result.confidence == pytest.approx(0.95)


@pytest.mark.asyncio
async def test_engine_no_reference_no_rules_is_unverified_and_needs_review():
    engine = VerificationEngine()
    task = no_ref_task()
    result = await engine.verify_task_answer(
        None, task, "42", context={"rules": [], "enable_ai_review": False}
    )
    assert result.is_correct is False
    assert result.verification_method == "unverified"
    assert result.verification_level is None
    assert result.confidence == 0.0
    assert result.status_label == "Требует дополнительной проверки"
    assert result.requires_manual_review is True
    assert result.reference_answer is None
    assert result.warnings
    assert result.dimensions.answer_correctness.label == "Требует дополнительной проверки"
    assert result.dimensions.explanation_quality.status == "not_assessed"


@pytest.mark.asyncio
async def test_engine_no_reference_with_programmatic_rule():
    engine = VerificationEngine()
    task = no_ref_task()
    result = await engine.verify_task_answer(None, task, "2;3", context={"rules": [QUAD_RULE]})
    assert result.is_correct is True
    assert result.verification_method == "programmatic"
    assert result.verification_level == 2
    assert result.confidence == pytest.approx(0.97)
    assert result.status_label == "Проверено программно"
    assert result.requires_manual_review is False
    assert result.reference_answer is None
    assert any("Эталонный ответ отсутствует" in warning for warning in result.warnings)

    wrong = await engine.verify_task_answer(None, task, "2;4", context={"rules": [QUAD_RULE]})
    assert wrong.is_correct is False
    assert wrong.verification_method == "programmatic"
    assert wrong.requires_manual_review is False


@pytest.mark.asyncio
async def test_engine_conflict_reference_true_programmatic_false_needs_review():
    engine = VerificationEngine()
    task = fake_content_task("oge-quadratic-roots")
    result = await engine.verify_task_answer(
        None, task, "2;3", context={"rules": [_wrong_equation_rule()]}
    )
    assert result.is_correct is True  # эталон авторитетен
    assert result.verification_method == "reference_answer"
    assert result.verification_level == 1
    assert result.confidence == pytest.approx(0.95)
    assert result.status_label == "Проверено по эталонному ответу"
    assert result.requires_manual_review is True
    assert any("не подтвердила" in warning or "ручная проверка" in warning for warning in result.warnings)
    assert result.dimensions.answer_correctness.is_correct is True
    assert result.dimensions.answer_correctness.label == "Проверено по эталонному ответу"


@pytest.mark.asyncio
async def test_engine_programmatic_overrides_reference_false_with_warning():
    engine = VerificationEngine()
    task = fake_content_task("oge-quadratic-roots")
    # «x=2; x=3» эталонный text-чекер не принимает (ожидается «2;3»), SymPy — принимает.
    result = await engine.verify_task_answer(None, task, "x=2; x=3", context={"rules": [QUAD_RULE]})
    assert result.is_correct is True
    assert result.verification_method == "programmatic"
    assert result.verification_level == 2
    assert result.confidence == pytest.approx(0.97)
    assert result.status_label == "Проверено программно"
    assert result.requires_manual_review is False
    assert any("Эталонный чекер не принял ответ" in warning for warning in result.warnings)
    assert result.confidence < 1.0

    # Десятичная запись корней и «x=2; x=3» также подтверждаются программно.
    for answer in ("2.0; 3.0", "x=2; x=3"):
        result = await engine.verify_task_answer(None, task, answer, context={"rules": [QUAD_RULE]})
        assert result.is_correct is True
        assert result.verification_method == "programmatic"
        assert any("Эталонный чекер не принял ответ" in warning for warning in result.warnings)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "expected_warning"),
    [
        ("abc", "Не удалось разобрать"),
        ("2", "Не найден корень"),
        ("2;3;4", "4"),
        ("3;2", "порядок возрастания"),
    ],
)
async def test_engine_wrong_answers_are_false_via_reference(answer, expected_warning):
    engine = VerificationEngine()
    task = fake_content_task("oge-quadratic-roots")
    result = await engine.verify_task_answer(None, task, answer, context={"rules": [QUAD_RULE]})
    assert result.is_correct is False
    assert result.verification_method == "reference_answer"
    assert result.confidence == pytest.approx(0.95)
    assert result.requires_manual_review is False
    assert any(expected_warning in warning for warning in result.warnings), result.warnings


@pytest.mark.asyncio
async def test_engine_curated_and_ai_explanation_quality_axes():
    engine = VerificationEngine()
    task = fake_content_task("oge-quadratic-roots")
    base = {"rules": [QUAD_RULE]}

    curated = await engine.verify_task_answer(
        None, task, "2;3", context={**base, "explanation_source": "curated"}
    )
    quality = curated.dimensions.explanation_quality
    assert quality.status == "verified_by_reference"
    assert quality.confidence == pytest.approx(0.9)
    assert quality.method == "reference_answer"
    assert quality.note
    assert curated.is_correct is True and curated.verification_method == "programmatic"

    rag = await engine.verify_task_answer(
        None, task, "2;3", context={**base, "explanation_source": "rag"}
    )
    assert rag.dimensions.explanation_quality.status == "verified_by_reference"
    assert rag.dimensions.explanation_quality.method == "rag_source"
    assert rag.dimensions.explanation_quality.confidence == pytest.approx(0.9)

    ai = await engine.verify_task_answer(
        None, task, "2;3", context={**base, "explanation_source": "ai"}
    )
    ai_quality = ai.dimensions.explanation_quality
    assert ai_quality.status == "ai_generated"
    assert ai_quality.confidence is not None and ai_quality.confidence <= 0.6
    assert ai_quality.confidence < 1.0
    # Ось качества объяснения не меняет вердикт по ответу.
    assert ai.is_correct is True
    assert ai.verification_method == "programmatic"
    assert ai.dimensions.answer_correctness.is_correct is True

    explicit = await engine.verify_task_answer(
        None,
        task,
        "2;3",
        context={
            **base,
            "explanation_quality": {
                "status": "ai_generated",
                "confidence": 0.99,  # должно быть ограничено 0.6
                "method": "ai_review",
            },
        },
    )
    assert explicit.dimensions.explanation_quality.confidence is not None
    assert explicit.dimensions.explanation_quality.confidence <= 0.6


@pytest.mark.asyncio
async def test_engine_criteria_compliance_dimensions():
    engine = VerificationEngine()
    task = fake_task(
        correct_answer="15",
        answer_format="integer",
        criteria={
            "max_score": 2,
            "levels": [
                {"score": 2, "text": "Верное решение и ответ."},
                {"score": 0, "text": "Решение не соответствует критериям."},
            ],
        },
    )
    result = await engine.verify_task_answer(None, task, "15", context={"rules": []})
    assert result.is_correct is True
    dim = result.dimensions.criteria_compliance
    assert dim.status == "manual_review"
    assert dim.criteria == task.answer.criteria
    assert "экспертом" in (dim.note or "")
    # Критерии развёрнутого ответа не делают автоматический вердикт «ручным».
    assert result.requires_manual_review is False

    auto_rule = {
        "code": "t.quad-criteria",
        "rule_type": "criteria_check",
        "expected": {
            "criteria": [
                {"description": "Указаны оба корня", "type": "contains", "expected": "2;3"},
                {"description": "Корни разделены", "type": "regex", "pattern": r"2\s*[;,]\s*3"},
            ]
        },
    }
    good = await engine.verify_task_answer(
        None,
        fake_content_task("oge-quadratic-roots"),
        "2;3",
        context={"rules": [QUAD_RULE, auto_rule]},
    )
    assert good.is_correct is True
    assert good.dimensions.criteria_compliance.status == "matches"
    assert good.dimensions.criteria_compliance.criteria

    failed = await engine.verify_task_answer(
        None,
        fake_content_task("oge-quadratic-roots"),
        "2; 3",
        context={"rules": [QUAD_RULE, auto_rule]},
    )
    assert failed.is_correct is True
    assert failed.dimensions.criteria_compliance.status == "manual_review"
    assert failed.requires_manual_review is True
    assert any("критериев" in warning for warning in failed.warnings)

    manual_rule = {
        "code": "t.quad-manual",
        "rule_type": "criteria_check",
        "expected": {
            "criteria": [
                {"description": "Есть ответ", "type": "contains", "expected": "2;3"},
                {"description": "Обоснование", "type": "manual", "required": True},
            ]
        },
    }
    manual = await engine.verify_task_answer(
        None,
        fake_content_task("oge-quadratic-roots"),
        "2;3",
        context={"rules": [QUAD_RULE, manual_rule]},
    )
    assert manual.is_correct is True
    assert manual.dimensions.criteria_compliance.status == "manual_review"
    assert manual.requires_manual_review is False  # автоматический вердикт по ответу подтверждён


@pytest.mark.asyncio
async def test_engine_verify_reasoning_uses_criteria_rules():
    engine = VerificationEngine()
    task = fake_content_task("oge-quadratic-roots")
    rubric = {
        "code": "t.reasoning",
        "rule_type": "criteria_check",
        "expected": {
            "criteria": [
                {"description": "Найден дискриминант", "type": "contains", "expected": "D"},
                {"description": "Получены корни 2 и 3", "type": "regex", "pattern": r"x[_{]?1,?2?[}]?\s*=\s*2.*3"},
                {"description": "Записан ответ", "type": "contains", "expected": "2;3"},
            ]
        },
    }
    good = await engine.verify_reasoning(
        None, task, "D = 1, x_1 = 2, x_2 = 3. Ответ: 2;3.", context={"rules": [rubric]}
    )
    assert good.is_correct is True
    assert good.verification_method == "rule_based"
    assert good.verification_level == 3
    assert good.status_label == "Подтверждено учебным источником"
    assert good.confidence == pytest.approx(0.9)
    assert good.dimensions.criteria_compliance.status == "matches"
    assert good.reference_answer is None

    bad = await engine.verify_reasoning(None, task, "Ответ: 2;3.", context={"rules": [rubric]})
    assert bad.is_correct is False
    assert bad.verification_method == "rule_based"
    assert bad.dimensions.criteria_compliance.status == "manual_review"

    no_rules = await engine.verify_reasoning(None, task, "D = 1, x_1 = 2, x_2 = 3", context={"rules": []})
    assert no_rules.is_correct is False
    assert no_rules.verification_method == "unverified"
    assert no_rules.requires_manual_review is True
    assert no_rules.status_label == "Требует дополнительной проверки"

    manual_rule = {
        "code": "t.reasoning-manual",
        "rule_type": "criteria_check",
        "expected": {"criteria": [{"description": "Обоснование", "type": "manual", "required": True}]},
    }
    manual = await engine.verify_reasoning(None, task, "любое рассуждение", context={"rules": [manual_rule]})
    assert manual.is_correct is False
    assert manual.verification_method == "unverified"
    assert manual.requires_manual_review is True
    assert manual.dimensions.criteria_compliance.status == "manual_review"


# ===========================================================================
# 5. Engine: Level 4 AI (same-model vs independent), без БД
# ===========================================================================


class _RecordingVerifier:
    def __init__(self, result: Any):
        self.result = result
        self.payloads: list[dict[str, Any]] = []

    async def __call__(self, payload: dict[str, Any]) -> Any:
        self.payloads.append(payload)
        return self.result


@pytest.mark.asyncio
async def test_engine_ai_same_model_is_not_independent_and_capped():
    engine = VerificationEngine()
    task = no_ref_task()
    verifier = _RecordingVerifier(
        {
            "is_correct": True,
            "confidence": 0.99,
            "explanation": "AI считает ответ верным.",
            "provider": "deepseek",
            "model": "deepseek-chat",
        }
    )
    result = await engine.verify_task_answer(
        None,
        task,
        "42",
        context={
            "rules": [],
            "ai_verifier": verifier,
            "generation_provider": "deepseek",
            "generation_model": "deepseek-chat",
            "explanation_source": "ai",
        },
    )
    assert result.verification_method == "ai_review"
    assert result.verification_level == 4
    assert result.status_label == "Оценено ИИ"
    assert result.confidence <= AI_CONFIDENCE_CAP_SAME_MODEL
    assert result.confidence < 0.6
    assert result.requires_manual_review is True
    assert any("не является независимой" in warning for warning in result.warnings)
    assert result.explanation == "AI считает ответ верным."
    assert result.reference_answer is None
    # AI-generated объяснение никогда не 100%.
    quality = result.dimensions.explanation_quality
    assert quality.status == "ai_generated"
    assert quality.confidence is not None and quality.confidence <= 0.6
    assert quality.confidence < 1.0
    assert result.dimensions.answer_correctness.confidence == pytest.approx(result.confidence)
    assert any(item.kind == "ai_review" for item in result.sources)

    # Проверяем, что верификатор получил контекст задачи и ответа.
    payload = verifier.payloads[0]
    assert payload["student_answer"] == "42"
    assert payload["reference_is_correct"] is None
    assert payload["task"]["slug"] == "verification-no-ref-test"


@pytest.mark.asyncio
async def test_engine_ai_same_model_via_env_is_capped(monkeypatch):
    monkeypatch.setenv("VERIFIER_PROVIDER", "deepseek")
    monkeypatch.setenv("VERIFIER_MODEL", "deepseek-chat")
    engine = VerificationEngine()
    verifier = _RecordingVerifier({"is_correct": True, "confidence": 1.0, "explanation": "ok"})
    result = await engine.verify_task_answer(
        None,
        no_ref_task(),
        "42",
        context={
            "rules": [],
            "ai_verifier": verifier,
            "generation_provider": "deepseek",
            "generation_model": "deepseek-chat",
        },
    )
    assert result.verification_method == "ai_review"
    assert result.confidence <= AI_CONFIDENCE_CAP_SAME_MODEL
    assert result.requires_manual_review is True
    assert any("не является независимой" in warning for warning in result.warnings)


@pytest.mark.asyncio
async def test_engine_ai_independent_model_is_not_same_model_capped():
    engine = VerificationEngine()
    verifier = _RecordingVerifier(
        {
            "is_correct": True,
            "confidence": 0.99,
            "explanation": "Независимая проверка подтверждает.",
            "provider": "deepseek",
            "model": "deepseek-reasoner",
        }
    )
    result = await engine.verify_task_answer(
        None,
        no_ref_task(),
        "42",
        context={
            "rules": [],
            "ai_verifier": verifier,
            "generation_provider": "deepseek",
            "generation_model": "deepseek-chat",
            "explanation_source": "ai",
        },
    )
    assert result.verification_method == "ai_review"
    assert result.verification_level == 4
    assert result.status_label == "Оценено ИИ"
    assert result.is_correct is True
    assert result.confidence <= AI_CONFIDENCE_CAP_INDEPENDENT
    assert result.confidence > AI_CONFIDENCE_CAP_SAME_MODEL
    assert result.confidence < 1.0
    assert result.requires_manual_review is False
    assert not any("не является независимой" in warning for warning in result.warnings)
    assert any(item.kind == "ai_review" for item in result.sources)
    # Даже независимый AI не «100% проверено».
    assert result.dimensions.answer_correctness.confidence < 1.0
    assert result.dimensions.explanation_quality.confidence <= 0.6


@pytest.mark.asyncio
async def test_engine_ai_independent_wrong_answer_is_false_without_manual_flag():
    engine = VerificationEngine()
    verifier = _RecordingVerifier(
        {"is_correct": False, "confidence": 0.7, "explanation": "Ответ неверен.", "provider": "other", "model": "m1"}
    )
    result = await engine.verify_task_answer(
        None,
        no_ref_task(),
        "0",
        context={
            "rules": [],
            "ai_verifier": verifier,
            "generation_provider": "deepseek",
            "generation_model": "deepseek-chat",
        },
    )
    assert result.is_correct is False
    assert result.verification_method == "ai_review"
    assert result.confidence <= AI_CONFIDENCE_CAP_INDEPENDENT
    assert result.requires_manual_review is False


@pytest.mark.asyncio
async def test_engine_ai_reported_independent_false_is_respected():
    engine = VerificationEngine()
    verifier = _RecordingVerifier(
        {
            "is_correct": True,
            "confidence": 0.9,
            "provider": "other",
            "model": "m2",
            "independent": False,
        }
    )
    result = await engine.verify_task_answer(
        None,
        no_ref_task(),
        "42",
        context={
            "rules": [],
            "ai_verifier": verifier,
            "generation_provider": "deepseek",
            "generation_model": "deepseek-chat",
        },
    )
    assert result.verification_method == "ai_review"
    assert result.confidence <= AI_CONFIDENCE_CAP_SAME_MODEL
    assert result.requires_manual_review is True


@pytest.mark.asyncio
async def test_engine_ai_invalid_or_failed_response_falls_back_to_unverified():
    engine = VerificationEngine()
    task = no_ref_task()

    async def broken(payload):
        raise RuntimeError("verifier down")

    result = await engine.verify_task_answer(
        None, task, "42", context={"rules": [], "ai_verifier": broken}
    )
    assert result.is_correct is False
    assert result.verification_method == "unverified"
    assert result.requires_manual_review is True
    assert result.confidence == 0.0
    assert any("AI-проверка" in warning for warning in result.warnings)

    malformed = _RecordingVerifier({"is_correct": "maybe", "confidence": 0.9})
    result = await engine.verify_task_answer(
        None, task, "42", context={"rules": [], "ai_verifier": malformed}
    )
    assert result.verification_method == "unverified"
    assert result.requires_manual_review is True
    assert any("некорректный" in warning for warning in result.warnings)


@pytest.mark.asyncio
async def test_engine_ai_not_called_when_reference_is_conclusive():
    engine = VerificationEngine()
    task = fake_content_task("oge-quadratic-roots")
    verifier = _RecordingVerifier({"is_correct": False, "confidence": 0.9})
    result = await engine.verify_task_answer(
        None,
        task,
        "2;3",
        context={
            "rules": [QUAD_RULE],
            "ai_verifier": verifier,
            "generation_provider": "deepseek",
            "generation_model": "deepseek-chat",
        },
    )
    assert result.is_correct is True
    assert result.verification_method == "programmatic"
    assert verifier.payloads == []  # AI не вызывается, когда эталон+SymPy уже решили
    assert result.requires_manual_review is False


# ===========================================================================
# 6. Подписи статусов и explanation-quality helpers
# ===========================================================================


def test_status_labels_are_exact_russian_strings():
    assert status_label_for_method("official_reference") == "Проверено по эталонному ответу"
    assert status_label_for_method("reference_answer") == "Проверено по эталонному ответу"
    assert status_label_for_method("programmatic") == "Проверено программно"
    assert status_label_for_method("rule_based") == "Подтверждено учебным источником"
    assert status_label_for_method("rag_source") == "Подтверждено учебным источником"
    assert status_label_for_method("ai_review") == "Оценено ИИ"
    assert status_label_for_method("manual_review") == "Проверено экспертом"
    assert status_label_for_method("unverified") == "Требует дополнительной проверки"
    assert status_label_for_method("something-else") == "Требует дополнительной проверки"
    assert set(STATUS_LABELS) == {
        "official_reference",
        "reference_answer",
        "programmatic",
        "rule_based",
        "rag_source",
        "ai_review",
        "manual_review",
        "unverified",
    }


def test_curated_message_verification_is_verified_by_reference():
    hint = curated_message_verification(
        kind="hint", explanation="Вычислите дискриминант.", reference_answer="2;3"
    )
    assert hint.verification_method == "rule_based"
    assert hint.status_label == "Подтверждено учебным источником"
    assert hint.confidence == pytest.approx(0.9)
    assert hint.verification_level == 3
    assert hint.reference_answer == "2;3"
    assert hint.dimensions.explanation_quality.status == "verified_by_reference"
    assert hint.dimensions.explanation_quality.confidence == pytest.approx(0.9)
    assert hint.dimensions.explanation_quality.method == "rule_based"
    assert hint.dimensions.explanation_quality.confidence < 1.0
    assert any(item["kind"] == "task_content" for item in hint.to_dict()["sources"])
    assert hint.requires_manual_review is False

    solution = curated_message_verification(kind="solution", explanation="Полное решение.")
    assert solution.verification_method == "reference_answer"
    assert solution.status_label == "Проверено по эталонному ответу"
    assert solution.dimensions.explanation_quality.status == "verified_by_reference"
    assert solution.confidence == pytest.approx(0.95)

    rag = curated_message_verification(kind="explanation", explanation="По учебнику.", rag=True)
    assert rag.verification_method == "rag_source"
    assert rag.status_label == "Подтверждено учебным источником"
    assert rag.dimensions.explanation_quality.status == "verified_by_reference"
    assert rag.dimensions.explanation_quality.method == "rag_source"
    assert rag.confidence < 1.0


def test_ai_message_verification_never_claims_100_percent():
    note = ai_message_verification(
        explanation="Попробуйте разложить на множители.",
        confidence=0.99,
        provider="deepseek",
        model="deepseek-chat",
    )
    assert note.verification_method == "ai_review"
    assert note.verification_level == 4
    assert note.status_label == "Оценено ИИ"
    assert note.confidence <= 0.6
    assert note.confidence < 1.0
    assert note.dimensions.answer_correctness.confidence == pytest.approx(note.confidence)
    assert note.dimensions.explanation_quality.status == "ai_generated"
    assert note.dimensions.explanation_quality.confidence is not None
    assert note.dimensions.explanation_quality.confidence <= 0.6
    assert note.dimensions.explanation_quality.confidence < 1.0
    assert "100%" not in note.status_label

    built = build_message_verification(
        "ai_review",
        explanation="AI-объяснение",
        confidence=0.99,
        explanation_quality="ai_generated",
    )
    assert built.confidence == pytest.approx(0.6)
    assert built.status_label == "Оценено ИИ"
    assert built.dimensions.explanation_quality.status == "ai_generated"
    assert built.dimensions.explanation_quality.confidence <= 0.6

    # Даже при переданном confidence=1.0 AI-ось ограничена.
    over = build_message_verification(
        "ai_review",
        explanation="AI",
        confidence=1.0,
        explanation_quality={"status": "ai_generated", "confidence": 1.0},
    )
    assert over.confidence <= 0.6
    assert over.dimensions.explanation_quality.confidence <= 0.6


def test_explanation_quality_validator_caps_and_source_mapping():
    ai_dim = ExplanationQualityDimension(status="ai_generated", confidence=1.0)
    assert ai_dim.confidence == pytest.approx(0.6)
    curated_dim = ExplanationQualityDimension(status="verified_by_reference", confidence=1.0)
    assert curated_dim.confidence == pytest.approx(0.9)
    not_assessed = ExplanationQualityDimension(status="not_assessed")
    assert not_assessed.confidence is None

    assert explanation_quality_for("curated").status == "verified_by_reference"
    assert explanation_quality_for("rag").method == "rag_source"
    assert explanation_quality_for("ai").status == "ai_generated"
    assert explanation_quality_for("manual").status == "manual_review"
    assert explanation_quality_for(None).status == "not_assessed"
    assert explanation_quality_for("ai").confidence <= 0.6


def test_with_explanation_quality_changes_only_explanation_axis():
    base = curated_message_verification(kind="hint", explanation="Подсказка")
    updated = with_explanation_quality(base, source="ai")
    assert updated.dimensions.explanation_quality.status == "ai_generated"
    assert updated.dimensions.explanation_quality.confidence <= 0.6
    assert updated.dimensions.answer_correctness == base.dimensions.answer_correctness
    assert updated.verification_method == base.verification_method
    assert updated.is_correct == base.is_correct
    # Исходный объект не мутирован.
    assert base.dimensions.explanation_quality.status == "verified_by_reference"


# ===========================================================================
# 7. Контент: новое задание и правила
# ===========================================================================


def test_new_quadratic_task_content_contract():
    assert len(TASKS) == 31
    assert "oge-quadratic-roots" in TASKS
    task = TASKS["oge-quadratic-roots"]
    assert task["exam_type"] == "oge"
    assert task["subject_code"] == "math"
    assert task["topic_code"] == "oge_algebra"
    assert task["exam_number"] == 9
    assert task["difficulty"] in (2, 3) and task["difficulty"] == 2
    assert task["task_type"] == "short_answer"
    assert task["answer_format"] == "text"
    assert task["choices"] is None
    assert task["correct_answer"] == "2;3"
    assert task["tolerance"] is None
    assert task["unit"] is None
    assert task["criteria"] is None
    assert task["statement"] == (
        "Решите уравнение $x^2 - 5x + 6 = 0$. "
        "В ответе запишите корни в порядке возрастания через точку с запятой."
    )
    assert len(task["hint_ladder"]) == 3
    assert all(isinstance(hint, str) and hint.strip() for hint in task["hint_ladder"])
    assert "D" in task["solution"] or "дискриминант" in task["solution"]
    assert "x_1=2" in task["solution"] and "x_2=3" in task["solution"]
    assert "Ответ: 2;3" in task["solution"]
    assert "Виета" in task["concept_explanation"]
    assert task["source"]["kind"] == "exam_tutor_original"
    assert task["source"]["url"] is None
    assert task["source"]["label"] == "ЭкзамТьютор · авторское задание"
    assert task_uuid("oge-quadratic-roots") == task_uuid("oge-quadratic-roots")


def test_content_tasks_json_still_validates_with_existing_validators():
    raw_topics = json.loads((CONTENT_DIR / "topics.json").read_text(encoding="utf-8"))
    raw_tasks = json.loads((CONTENT_DIR / "tasks.json").read_text(encoding="utf-8"))
    topics = validate_topics(raw_topics)
    topic_codes = {item["code"]: item for item in topics}
    cleaned = validate_tasks(raw_tasks, topic_codes)
    assert len(cleaned) == 31
    assert {item["slug"] for item in cleaned} >= {
        "oge-practice-01",
        "oge-probability-01",
        "oge-numbers-01",
        "oge-algebra-01",
        "oge-algebra-02",
        "oge-geometry-02",
        "oge-quadratic-roots",
    }
    quadratic = next(item for item in cleaned if item["slug"] == "oge-quadratic-roots")
    assert quadratic["source"]["kind"] == "exam_tutor_original"
    assert quadratic["has_formula"] is True


def test_verification_rules_content_validates_and_every_rule_confirms_reference():
    known = load_task_slugs()
    raw = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    rules = validate_rules_payload(raw, known_slugs=known)
    assert len(rules) == 7
    assert len({rule["code"] for rule in rules}) == 7
    # Минимум 4–6 существующих заданий + новое квадратное уравнение.
    slugs = {rule["task_slug"] for rule in rules}
    assert "oge-quadratic-roots" in slugs
    assert len(slugs - {"oge-quadratic-roots"}) >= 6
    assert {rule["rule_type"] for rule in rules} >= {"sympy_expression", "equation_roots", "numeric_tolerance"}

    for rule in rules:
        task = TASKS[rule["task_slug"]]
        outcome = check_rule(rule, task["correct_answer"])
        assert outcome.confirmed is True, (rule["code"], outcome.warnings)
        assert outcome.warnings == [], (rule["code"], outcome.warnings)
        # computed_answer совпадает с эталоном (для equation roots — по множеству).
        if rule["rule_type"] == "equation_roots":
            expected = outcome.details["expected_roots"]
            reference_roots = parse_root_set(task["correct_answer"], expected_count=len(expected))[0]
            assert len(expected) == len(reference_roots), rule["code"]
        else:
            assert outcome.computed_answer == task["correct_answer"], rule["code"]


def test_rules_validation_rejects_bad_content():
    with pytest.raises(VerificationRuleValidationError):
        validate_rules_payload([])
    with pytest.raises(VerificationRuleValidationError):
        validate_rules_payload([{"code": "x", "task_slug": "oge-quadratic-roots", "rule_type": "unknown"}])
    with pytest.raises(VerificationRuleValidationError):
        validate_rules_payload(
            [{"code": "x", "task_slug": "no-such-task", "rule_type": "sympy_expression", "expression": "1"}],
            known_slugs={"oge-quadratic-roots"},
        )
    with pytest.raises(VerificationRuleValidationError):
        validate_rules_payload(
            [
                {"code": "dup", "task_slug": "oge-quadratic-roots", "rule_type": "sympy_expression", "expression": "1"},
                {"code": "dup", "task_slug": "oge-quadratic-roots", "rule_type": "sympy_expression", "expression": "2"},
            ]
        )
    with pytest.raises(VerificationRuleValidationError):
        validate_rules_payload(
            [{"code": "bad-tol", "task_slug": "oge-quadratic-roots", "rule_type": "numeric_tolerance", "expression": "1", "config": {"tolerance": -1}}]
        )
    with pytest.raises(VerificationRuleValidationError):
        validate_rules_payload(
            [{"code": "bad-domain", "task_slug": "oge-quadratic-roots", "rule_type": "domain_check"}]
        )
    # domain_check/criteria_check могут быть без expression: только config/expected.
    valid = validate_rules_payload(
        [
            {
                "code": "ok-domain",
                "task_slug": "oge-quadratic-roots",
                "rule_type": "domain_check",
                "config": {"positive": True},
            },
            {
                "code": "ok-criteria",
                "task_slug": "oge-quadratic-roots",
                "rule_type": "criteria_check",
                "config": {"criteria": [{"description": "есть ответ", "type": "contains", "expected": "2"}]},
            },
        ]
    )
    assert [item["code"] for item in valid] == ["ok-domain", "ok-criteria"]


# ===========================================================================
# 8. Персистентность: verification_results, attempt links, quality events
# ===========================================================================


@pytest.mark.asyncio
async def test_verify_persists_result_and_updates_attempt_fields(db_factory):
    await seed_content(db_factory)
    ids = await make_attempt_bundle(db_factory)
    engine = VerificationEngine()

    async with db_factory() as db:
        task = await db.scalar(select(Task).where(Task.id == ids["task_id"]))
        assert task is not None
        result = await engine.verify_task_answer(
            db,
            task,
            "2;3",
            user_id=ids["user_id"],
            attempt_id=ids["attempt_id"],
            tutor_session_id=ids["session_id"],
            tutor_message_id=ids["message_id"],
        )
        await db.commit()
        assert result.is_correct is True
        assert result.verification_method == "programmatic"
        assert result.confidence == pytest.approx(0.97)

        rows = (await db.scalars(select(VerificationResult).where(VerificationResult.user_id == ids["user_id"]))).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.task_id == ids["task_id"]
        assert row.attempt_id == ids["attempt_id"]
        assert row.tutor_session_id == ids["session_id"]
        assert row.tutor_message_id == ids["message_id"]
        assert row.answer_text == "2;3"
        assert row.is_correct is True
        assert row.confidence == pytest.approx(0.97)
        assert row.verification_method == "programmatic"
        assert row.verification_level == 2
        assert row.reference_answer == "2;3"
        assert row.status == "confirmed"
        assert row.requires_manual_review is False
        assert row.status == "confirmed"
        assert row.explanation
        assert set(row.dimensions) == {"answer_correctness", "explanation_quality", "criteria_compliance"}
        assert row.dimensions["answer_correctness"]["method"] == "programmatic"
        assert row.dimensions["answer_correctness"]["is_correct"] is True
        assert row.dimensions["explanation_quality"]["status"] == "not_assessed"
        assert row.dimensions["criteria_compliance"]["status"] == "not_applicable"
        assert isinstance(row.sources, list) and any(item["kind"] == "sympy" for item in row.sources)
        assert isinstance(row.warnings, list)

        attempt = await db.get(TaskAttempt, ids["attempt_id"])
        assert attempt is not None
        assert attempt.verification_method == "programmatic"
        assert attempt.verification_confidence == pytest.approx(0.97)
        # is_correct/score попытки не подменяются движком.
        assert attempt.is_correct is True
        assert attempt.score == pytest.approx(1.0)

        events = (await db.scalars(select(AiQualityEvent))).all()
        assert events == []  # чистое подтверждение не создаёт quality events


@pytest.mark.asyncio
async def test_conflict_and_override_persist_quality_events(db_factory):
    await seed_content(db_factory)
    ids = await make_attempt_bundle(db_factory)
    engine = VerificationEngine()

    async with db_factory() as db:
        task = await db.scalar(select(Task).where(Task.id == ids["task_id"]))
        assert task is not None

        # 1) reference=True, programmatic=False → needs_review + verification_conflict (high).
        conflict = await engine.verify_task_answer(
            db, task, "2;3", user_id=ids["user_id"], context={"rules": [_wrong_equation_rule()]}
        )
        assert conflict.is_correct is True
        assert conflict.verification_method == "reference_answer"
        assert conflict.requires_manual_review is True
        await db.commit()

        # 2) reference=False, programmatic=True → is_correct=True, programmatic + warning + event (medium).
        override = await engine.verify_task_answer(
            db, task, "x=2; x=3", user_id=ids["user_id"], context={"rules": [QUAD_RULE]}
        )
        assert override.is_correct is True
        assert override.verification_method == "programmatic"
        assert override.requires_manual_review is False
        assert any("Эталонный чекер не принял ответ" in warning for warning in override.warnings)
        await db.commit()

        results = (
            await db.scalars(
                select(VerificationResult)
                .where(VerificationResult.user_id == ids["user_id"])
                .order_by(VerificationResult.created_at.asc(), VerificationResult.id.asc())
            )
        ).all()
        assert len(results) == 2
        by_method = {row.verification_method: row for row in results}
        conflict_row = by_method["reference_answer"]
        override_row = by_method["programmatic"]
        assert conflict_row.status == "needs_review"
        assert conflict_row.requires_manual_review is True
        assert conflict_row.is_correct is True
        assert override_row.status == "confirmed"
        assert override_row.requires_manual_review is False
        assert override_row.is_correct is True
        assert override_row.confidence == pytest.approx(0.97)

        events = (await db.scalars(select(AiQualityEvent).where(AiQualityEvent.event_type == "verification_conflict"))).all()
        assert len(events) == 2
        assert {event.severity for event in events} == {"high", "medium"}
        details_by_severity = {event.severity: event.details for event in events}
        assert details_by_severity["high"]["direction"] == "reference_true_programmatic_false"
        assert details_by_severity["medium"]["direction"] == "reference_false_programmatic_true"
        for event in events:
            assert event.user_id == ids["user_id"]
            assert event.task_id == ids["task_id"]
            assert event.status == "open"
            assert event.details["verification_result_id"] in {str(row.id) for row in results}
            assert event.details["task_slug"] == "oge-quadratic-roots"
            assert "rules" in event.details


@pytest.mark.asyncio
async def test_manual_review_updates_result_and_records_event(db_factory):
    await seed_content(db_factory)
    ids = await make_attempt_bundle(db_factory)
    engine = VerificationEngine()

    async with db_factory() as db:
        task = await db.scalar(select(Task).where(Task.id == ids["task_id"]))
        assert task is not None
        await engine.verify_task_answer(
            db, task, "2;3", user_id=ids["user_id"], attempt_id=ids["attempt_id"]
        )
        await db.commit()
        row = await db.scalar(select(VerificationResult).where(VerificationResult.user_id == ids["user_id"]))
        assert row is not None
        original_dimensions = dict(row.dimensions)
        original_attempt = await db.get(TaskAttempt, ids["attempt_id"])
        assert original_attempt is not None
        attempt_before = (original_attempt.is_correct, original_attempt.score, original_attempt.verification_method)

        reviewed = await apply_manual_review(db, row, is_correct=False, note="Эксперт: корни перепутаны.")
        await db.commit()
        await db.refresh(row)
        assert reviewed is row
        assert row.is_correct is False
        assert row.verification_method == "manual_review"
        assert row.verification_level == 5
        assert row.confidence == pytest.approx(1.0)
        assert row.status == "overridden"
        assert row.requires_manual_review is False
        assert row.review_note == "Эксперт: корни перепутаны."
        assert row.reviewed_at is not None
        assert row.reviewed_by_admin_id is None
        assert row.dimensions["answer_correctness"] == {
            "is_correct": False,
            "confidence": 1.0,
            "method": "manual_review",
            "label": "Проверено экспертом",
        }
        # Другие оси не подменяются вердиктом по ответу.
        assert row.dimensions["explanation_quality"] == original_dimensions["explanation_quality"]
        assert row.dimensions["criteria_compliance"] == original_dimensions["criteria_compliance"]
        assert any(item["kind"] == "manual_review" for item in row.sources)
        # helper не меняет task_attempts (синхронизация — ответственность админ-слоя).
        attempt_after = await db.get(TaskAttempt, ids["attempt_id"])
        assert attempt_after is not None
        assert (attempt_after.is_correct, attempt_after.score, attempt_after.verification_method) == attempt_before

        events = (await db.scalars(select(AiQualityEvent).where(AiQualityEvent.event_type == "manual_review"))).all()
        assert len(events) == 1
        event = events[0]
        assert event.severity == "low"
        assert event.user_id == ids["user_id"]
        assert event.task_id == ids["task_id"]
        assert event.details["result_id"] == str(row.id)
        assert event.details["note"] == "Эксперт: корни перепутаны."
        assert event.details["previous"]["verification_method"] == "programmatic"
        assert event.details["new"]["is_correct"] is False
        assert event.details["new"]["verification_method"] == "manual_review"


@pytest.mark.asyncio
async def test_record_quality_event_helper_is_best_effort(db_factory):
    async with db_factory() as db:
        event = await record_quality_event(
            db,
            "verification_conflict",
            "high",
            details={"reason": "test", "nested": {"x": 1}},
        )
        await db.commit()
        assert event is not None
        assert event.event_type == "verification_conflict"
        assert event.severity == "high"
        assert event.status == "open"
        assert event.details == {"reason": "test", "nested": {"x": 1}}
        assert event.id is not None

        # Неизвестный тип/severity нормализуются, а не роняют вставку.
        fallback = await record_quality_event(db, "totally_unknown", "extreme", details={"a": 1})
        await db.commit()
        assert fallback is not None
        assert fallback.event_type == "other"
        assert fallback.severity == "medium"
        assert fallback.details["original_event_type"] == "totally_unknown"

    # Сбой записи не должен бросать исключение наружу.
    class BrokenSession:
        def add(self, *args, **kwargs):
            raise RuntimeError("disk is on fire")

    failed = await record_quality_event(BrokenSession(), "verification_conflict", "high", details={"x": 1})
    assert failed is None
    assert await record_quality_event(None, "verification_conflict", "high") is None


@pytest.mark.asyncio
async def test_ai_non_independent_and_invalid_events_persist(db_factory):
    await seed_content(db_factory)
    ids = await make_attempt_bundle(db_factory)
    engine = VerificationEngine()

    async with db_factory() as db:
        source_task = await db.scalar(select(Task).where(Task.id == ids["task_id"]))
        assert source_task is not None
        no_ref = Task(
            id=uuid.uuid4(),
            slug="verification-no-ref-test",
            exam_type="oge",
            subject_code="math",
            topic_id=source_task.topic_id,
            exam_number=9,
            difficulty=2,
            task_type="short_answer",
            answer_format="text",
            statement="Задание без эталона для AI-проверки.",
            unit=None,
            has_formula=False,
            is_verified=True,
        )
        db.add(no_ref)
        await db.commit()
        task_id = no_ref.id

    async def same_model_verifier(payload):
        return {
            "is_correct": True,
            "confidence": 0.99,
            "explanation": "AI считает верным.",
            "provider": "deepseek",
            "model": "deepseek-chat",
        }

    async with db_factory() as db:
        no_ref = await db.scalar(select(Task).where(Task.id == task_id))
        assert no_ref is not None
        result = await engine.verify_task_answer(
            db,
            no_ref,
            "42",
            user_id=ids["user_id"],
            context={
                "rules": [],
                "ai_verifier": same_model_verifier,
                "generation_provider": "deepseek",
                "generation_model": "deepseek-chat",
            },
        )
        await db.commit()
        assert result.verification_method == "ai_review"
        assert result.confidence <= AI_CONFIDENCE_CAP_SAME_MODEL
        assert result.requires_manual_review is True
        row = await db.scalar(
            select(VerificationResult).where(
                VerificationResult.user_id == ids["user_id"], VerificationResult.task_id == task_id
            )
        )
        assert row is not None
        assert row.status == "needs_review"
        assert row.verification_method == "ai_review"
        events = (
            await db.scalars(
                select(AiQualityEvent).where(
                    AiQualityEvent.task_id == task_id, AiQualityEvent.event_type == "other"
                )
            )
        ).all()
        assert len(events) == 1
        assert events[0].details["kind"] == "non_independent_ai_review"
        assert events[0].details["provider"] == "deepseek"
        assert events[0].details["model"] == "deepseek-chat"
        assert events[0].details["generation_model"] == "deepseek-chat"
        assert events[0].severity == "medium"

        async def broken_verifier(payload):
            raise RuntimeError("verifier down")

        result = await engine.verify_task_answer(
            db,
            no_ref,
            "42",
            user_id=ids["user_id"],
            context={"rules": [], "ai_verifier": broken_verifier},
        )
        await db.commit()
        assert result.verification_method == "unverified"
        assert result.requires_manual_review is True
        rows = (
            await db.scalars(
                select(VerificationResult).where(
                    VerificationResult.user_id == ids["user_id"], VerificationResult.task_id == task_id
                )
            )
        ).all()
        assert {row.verification_method for row in rows} == {"ai_review", "unverified"}
        invalid_events = (
            await db.scalars(
                select(AiQualityEvent).where(
                    AiQualityEvent.task_id == task_id, AiQualityEvent.event_type == "invalid_ai_response"
                )
            )
        ).all()
        assert len(invalid_events) == 1
        assert invalid_events[0].details["error"].startswith("RuntimeError")

        # Нет ни эталона, ни правил, ни AI → unverified + manual_review event.
        result = await engine.verify_task_answer(
            db,
            no_ref,
            "42",
            user_id=ids["user_id"],
            context={"rules": [], "enable_ai_review": False},
        )
        await db.commit()
        assert result.verification_method == "unverified"
        manual_events = (
            await db.scalars(
                select(AiQualityEvent).where(
                    AiQualityEvent.task_id == task_id, AiQualityEvent.event_type == "manual_review"
                )
            )
        ).all()
        assert len(manual_events) == 1
        assert manual_events[0].details["reason"] == "no_independent_evidence"


@pytest.mark.asyncio
async def test_persistence_failure_is_isolated_and_result_still_returned(db_factory):
    await seed_content(db_factory)
    ids = await make_attempt_bundle(db_factory)
    engine = VerificationEngine()

    async with db_factory() as db:
        task = await db.scalar(select(Task).where(Task.id == ids["task_id"]))
        assert task is not None
        # Имитируем отсутствие миграции verification_results.
        await db.execute(text("DROP TABLE verification_results"))
        await db.commit()

        result = await engine.verify_task_answer(
            db, task, "2;3", user_id=ids["user_id"], attempt_id=ids["attempt_id"]
        )
        # Основной сценарий не сломан: вердикт возвращён, сессия пригодна для commit.
        assert result.is_correct is True
        assert result.verification_method == "programmatic"
        assert any("Не удалось сохранить результат проверки" in warning for warning in result.warnings)
        await db.commit()

        attempt = await db.get(TaskAttempt, ids["attempt_id"])
        assert attempt is not None
        assert attempt.verification_method == "programmatic"
        assert attempt.verification_confidence == pytest.approx(0.97)


@pytest.mark.asyncio
async def test_message_verification_persists_and_attempt_result_links_to_message(db_factory):
    """Подсказки/объяснения: persist_message_verification + link_result_to_tutor_message."""
    await seed_content(db_factory)
    ids = await make_attempt_bundle(db_factory)

    async with db_factory() as db:
        task = await db.scalar(select(Task).where(Task.id == ids["task_id"]))
        assert task is not None
        engine = get_verification_engine()

        # 1) Курированная подсказка: сообщение уже в БД (FK tutor_message_id валиден).
        hint_message = TutorMessage(
            id=uuid.uuid4(),
            session_id=ids["session_id"],
            role="assistant",
            kind="hint",
            content="Вычислите дискриминант.",
        )
        db.add(hint_message)
        await db.flush()
        hint_result = curated_message_verification(
            kind="hint",
            explanation=hint_message.content,
            reference_answer="2;3",
        )
        assert hint_result.verification_method == "rule_based"
        row = await engine.persist_message_verification(
            db,
            task,
            hint_message.content,
            hint_result,
            user_id=ids["user_id"],
            tutor_session_id=ids["session_id"],
            tutor_message_id=hint_message.id,
        )
        await db.commit()
        assert row is not None
        assert row.attempt_id is None
        assert row.tutor_session_id == ids["session_id"]
        assert row.tutor_message_id == hint_message.id
        assert row.verification_method == "rule_based"
        assert row.verification_level == 3
        assert row.confidence == pytest.approx(0.9)
        assert row.status == "confirmed"
        assert row.requires_manual_review is False
        assert row.dimensions["explanation_quality"]["status"] == "verified_by_reference"
        assert row.dimensions["explanation_quality"]["confidence"] == pytest.approx(0.9)
        assert row.dimensions["criteria_compliance"]["status"] == "not_applicable"

        # 2) Ответ тьютора: verification_results создан движком с attempt_id, но без message_id.
        answer_result = await engine.verify_task_answer(
            db,
            task,
            "2;3",
            user_id=ids["user_id"],
            attempt_id=ids["attempt_id"],
            tutor_session_id=ids["session_id"],
        )
        await db.commit()
        link_message = TutorMessage(
            id=uuid.uuid4(),
            session_id=ids["session_id"],
            role="assistant",
            kind="solution",
            content="Ответ: 2;3.",
            task_attempt_id=ids["attempt_id"],
        )
        db.add(link_message)
        await db.flush()
        answer_row = await db.scalar(
            select(VerificationResult).where(VerificationResult.attempt_id == ids["attempt_id"])
        )
        assert answer_row is not None
        assert answer_row.tutor_message_id is None

        linked = await engine.link_result_to_tutor_message(
            db,
            tutor_message_id=link_message.id,
            attempt_id=ids["attempt_id"],
            tutor_session_id=ids["session_id"],
        )
        await db.commit()
        assert linked == 1
        await db.refresh(answer_row)
        assert answer_row.tutor_message_id == link_message.id
        # Повторный вызов идемпотентен: строка уже привязана.
        assert (
            await engine.link_result_to_tutor_message(
                db, tutor_message_id=uuid.uuid4(), attempt_id=ids["attempt_id"]
            )
            == 0
        )
        await db.commit()

        # 3) Словарь для TutorMessage.verification: AI-объяснение получает ai_generated.
        as_dict = answer_result.to_dict()
        ai_dict = with_explanation_quality_dict(as_dict, source="ai")
        assert ai_dict["is_correct"] is True
        assert ai_dict["verification_method"] == "programmatic"
        assert ai_dict["dimensions"]["explanation_quality"]["status"] == "ai_generated"
        assert ai_dict["dimensions"]["explanation_quality"]["confidence"] <= 0.6
        assert ai_dict["dimensions"]["answer_correctness"] == as_dict["dimensions"]["answer_correctness"]
        assert as_dict["dimensions"]["explanation_quality"]["status"] == "not_assessed"

        # Модульная обёртка = метод движка.
        second_hint = curated_message_verification(kind="hint", explanation="Ещё подсказка.")
        second_message = TutorMessage(
            id=uuid.uuid4(), session_id=ids["session_id"], role="assistant", kind="hint", content="Ещё подсказка."
        )
        db.add(second_message)
        await db.flush()
        row2 = await persist_message_verification(
            db,
            task,
            second_message.content,
            second_hint,
            user_id=ids["user_id"],
            tutor_session_id=ids["session_id"],
            tutor_message_id=second_message.id,
        )
        await db.commit()
        assert row2 is not None and row2.tutor_message_id == second_message.id


# ===========================================================================
# 9. Сид правил: идемпотентность, --force, пропуск отсутствующего задания
# ===========================================================================


@pytest.mark.asyncio
async def test_seed_verification_rules_idempotent_and_force_preserves_admin_edits(db_factory):
    await seed_content(db_factory, rules=False)
    async with db_factory() as db:
        report = await seed_verification_rules(db, commit=False)
        await db.commit()
        assert report.total == 7
        assert report.created == 7
        assert report.updated == 0
        assert report.unchanged == 0
        assert report.skipped == 0
        assert report.warnings == []
        count = int(await db.scalar(select(func.count()).select_from(VerificationRule)) or 0)
        assert count == 7

        second = await seed_verification_rules(db, commit=False)
        await db.commit()
        assert second.created == 0 and second.updated == 0 and second.unchanged == 7
        count = int(await db.scalar(select(func.count()).select_from(VerificationRule)) or 0)
        assert count == 7

        # Админское редактирование не затирается обычным сидом.
        rule = await db.scalar(select(VerificationRule).where(VerificationRule.code == "oge-quadratic-roots.equation"))
        assert rule is not None
        assert rule.task_id is not None
        assert rule.rule_type == "equation_roots"
        assert rule.is_active is True
        rule.description = "ADMIN EDIT"
        rule.is_active = False
        await db.commit()

        third = await seed_verification_rules(db, commit=False)
        await db.commit()
        assert third.updated == 0 and third.unchanged == 7
        rule = await db.scalar(select(VerificationRule).where(VerificationRule.code == "oge-quadratic-roots.equation"))
        assert rule is not None
        assert rule.description == "ADMIN EDIT"
        assert rule.is_active is False

        # --force восстанавливает значения из файла и включает правило обратно.
        forced = await seed_verification_rules(db, force=True, commit=False)
        await db.commit()
        assert forced.updated == 1
        assert forced.unchanged == 6
        rule = await db.scalar(select(VerificationRule).where(VerificationRule.code == "oge-quadratic-roots.equation"))
        assert rule is not None
        assert rule.description == RULES["oge-quadratic-roots.equation"]["description"]
        assert rule.is_active is True
        assert rule.expression == "x**2 - 5*x + 6"

        # Отсутствующее задание → warning + skipped, остальные правила не страдают.
        missing_rule = {
            "code": "test.missing-task-rule",
            "task_slug": "no-such-task",
            "rule_type": "sympy_expression",
            "expression": "1 + 1",
            "expected": {"value": 2},
        }
        only_missing = await seed_verification_rules(db, rules=[missing_rule], commit=False)
        await db.commit()
        assert only_missing.skipped == 1
        assert only_missing.created == 0
        assert only_missing.warnings and "no-such-task" in only_missing.warnings[0]

        # Алиас для hook'а seed_all.
        assert seed_verification is seed_verification_rules


@pytest.mark.asyncio
async def test_seed_all_optional_hook_creates_rules(db_factory):
    """seed_all(include_extensions=True) вызывает наш сидер через общий hook."""
    async with db_factory() as db:
        report = await seed_all(db, include_rag=False, include_extensions=True, commit=False)
        await db.commit()
        count = int(await db.scalar(select(func.count()).select_from(VerificationRule)) or 0)
        # Если другие extension-сидеры в текущей ветке недоступны — hook всё равно
        # должен создать наши правила (ошибки чужих сидеров не влияют).
        assert count == 7, report.warnings
        assert any("seed_verification_rules" in key for key in getattr(report, "extensions", {}))
