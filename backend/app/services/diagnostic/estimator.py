"""Оценка знаний: гибрид Elo-подобной способности и байесовского mastery.

Модель (не IRT-полноценно, а прозрачная эвристика):

* **Способность** ``theta`` (логиты, [-2.5; 2.5]) обновляется Elo-подобно:
  ``theta += K * w * (score - p)``, где ``p`` — прогноз верного ответа по
  калибровке задания (3PL-подобно: ``c + (1-c) * sigmoid(a*(theta-b))``).
* **Mastery навыка** — Beta-подобное байесовское обновление с учётом slip и
  guess: верный ответ добавляет ``(1-slip, slip)``, неверный — ``(guess, 1-guess)``
  к псевдо-счётчикам ``(alpha, beta)``. Поэтому одна ошибка **не обнуляет**
  знание (mastery ≈ 0.42), а серия ошибок плавно снижает его к ``guess``;
  серия верных — поднимает к ``1 - slip``.
* **Вес доказательства** ``w`` (0.2..1.0) зависит от подсказок (hints) и
  времени ответа: подсказки и слишком быстрый ответ дают меньше уверенности.
  В диагностике подсказок нет.
* **Confidence** — уверенность в оценке, а не вероятность освоения:
  ``1 - exp(-W / 0.65)``, где ``W`` — накопленный вес доказательств. После
  одного полного наблюдения ≈ 0.785, поэтому early-stop достижим после 8
  ответов при ≥6 оценённых навыках. (Слишком быстрые ответы снижают вес и
  могут отложить early-stop.)
* **Калибровки** заданий обновляются online-Elo: ``b += K_b * (p - s)``;
  верный ответ понижает сложность задания (оно оказалось легче ожидаемого),
  неверный — повышает. Счётчики ``attempts_count``/``correct_count``/
  ``avg_time_ms`` обновляются детерминированно. Направление — стандартное для
  Elo-рейтинга «сложности»: чем чаще задание решают верно, тем ниже его ``b``.

``record_skill_evidence(...)`` — публичный helper для обычных попыток и тьютора:
обновляет ``skill_mastery``/``skill_mastery_history``/``question_calibrations``
по всем связям задания (``task_skill_links``). Не коммитит; вызывает flush.

``knowledge_map`` (тема-уровень) материализуется существующим сервисом
``app.services.learning.recompute_knowledge_for_exam`` — вызывайте его после
диагностики (сервис делает это в ``_finalize``) или после попыток (уже делает
``record_task_attempt``). См. ``materialize_knowledge_map`` ниже.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.services.diagnostic.selection import (
    ABILITY_MAX,
    ABILITY_MIN,
    Calibration,
    SkillState,
    predict_correct,
)
from app.services.diagnostic.skill_graph import SkillGraph, load_skill_graph

# ---------------------------------------------------------------------------
# Константы модели
# ---------------------------------------------------------------------------
MAX_QUESTIONS = 10
EARLY_STOP_MIN_ANSWERS = 8
EARLY_STOP_MIN_SKILLS = 6
EARLY_STOP_MEAN_CONFIDENCE = 0.78

SLIP = 0.15  # P(неверно | навык освоен)
GUESS = 0.25  # P(верно | навык не освоен) — для short answer завышено намеренно (мягкий prior)
PRIOR_STRENGTH = 2.0  # Beta(1, 1): prior mean 0.5
CONFIDENCE_K = 0.65
ABILITY_K = 0.75
CALIBRATION_K = 0.25
CALIBRATION_B_MIN = -3.0
CALIBRATION_B_MAX = 3.0

FAST_RESPONSE_MS = 3000
SLOW_RESPONSE_MS = 300_000
FAST_RESPONSE_FACTOR = 0.60
SLOW_RESPONSE_FACTOR = 0.85
HINT_PENALTY = 0.5
MIN_EVIDENCE_WEIGHT = 0.2
MAX_EVIDENCE_WEIGHT = 1.0

EVIDENCE_SOURCES = ("diagnostic", "attempt", "manual")


# ---------------------------------------------------------------------------
# Чистые функции
# ---------------------------------------------------------------------------
def _clamp(value: float, low: float, high: float) -> float:
    if value != value:  # NaN
        return low
    return max(low, min(high, value))


def evidence_weight(
    response_time_ms: int | None = None,
    hints_used: int | None = 0,
    *,
    base_weight: float = 1.0,
) -> float:
    """Вес доказательства 0.2..1.0 с учётом подсказок и времени ответа.

    * hints: ``1 / (1 + 0.5 * hints)`` — каждая подсказка снижает вклад;
    * слишком быстрый ответ (< 3 c) — 0.6 (вероятно угадывание);
    * очень долгий (> 5 мин) — 0.85 (усталость/неуверенность);
    * ``response_time_ms is None`` — штрафа нет (клиент не прислал время).
    """
    try:
        hints = max(0, int(hints_used or 0))
    except (TypeError, ValueError):
        hints = 0
    weight = float(base_weight)
    if weight <= 0:
        return 0.0
    weight *= 1.0 / (1.0 + HINT_PENALTY * hints)
    if response_time_ms is not None:
        try:
            elapsed = max(0, int(response_time_ms))
        except (TypeError, ValueError):
            elapsed = 0
        if elapsed < FAST_RESPONSE_MS:
            weight *= FAST_RESPONSE_FACTOR
        elif elapsed > SLOW_RESPONSE_MS:
            weight *= SLOW_RESPONSE_FACTOR
    return round(_clamp(weight, MIN_EVIDENCE_WEIGHT, MAX_EVIDENCE_WEIGHT), 4)


def confidence_from_weight(total_weight: float) -> float:
    """Confidence = 1 - exp(-W / K); W — суммарный вес доказательств."""
    weight = max(0.0, float(total_weight or 0.0))
    if weight <= 0:
        return 0.0
    return round(_clamp(1.0 - math.exp(-weight / CONFIDENCE_K), 0.0, 0.9999), 4)


def weight_from_confidence(confidence: float) -> float:
    """Обратное преобразование confidence → накопленный вес W."""
    value = _clamp(float(confidence or 0.0), 0.0, 0.9999)
    if value <= 0:
        return 0.0
    return -CONFIDENCE_K * math.log(1.0 - value)


def update_mastery(
    *,
    mastery: float = 0.5,
    confidence: float = 0.0,
    attempts: int = 0,
    is_correct: bool,
    weight: float = 1.0,
) -> tuple[float, float]:
    """Байесовское обновление mastery (Beta + slip/guess). Возвращает (mastery, confidence).

    Состояние восстанавливается из ``mastery`` и ``attempts``: сила prior
    ``PRIOR_STRENGTH + attempts``; ``alpha = mastery * strength``,
    ``beta = (1 - mastery) * strength``. Это приближение достаточно для
    последовательных обновлений (см. docstring модуля).
    """
    w = max(0.0, float(weight or 0.0))
    if w <= 0:
        return round(_clamp(float(mastery), 0.0, 1.0), 4), round(
            _clamp(float(confidence), 0.0, 1.0), 4
        )
    count = max(0, int(attempts or 0))
    old_mastery = _clamp(float(mastery if mastery is not None else 0.5), 0.01, 0.99)
    if count == 0:
        old_mastery = 0.5
    strength = PRIOR_STRENGTH + count
    alpha = old_mastery * strength
    beta = (1.0 - old_mastery) * strength
    if is_correct:
        alpha += w * (1.0 - SLIP)
        beta += w * SLIP
    else:
        alpha += w * GUESS
        beta += w * (1.0 - GUESS)
    new_mastery = _clamp(alpha / (alpha + beta), 0.0, 1.0)

    accumulated = weight_from_confidence(confidence)
    new_confidence = confidence_from_weight(accumulated + w)
    return round(new_mastery, 4), round(new_confidence, 4)


def update_ability(
    theta: float,
    *,
    is_correct: bool,
    score: float | None = None,
    difficulty: int = 2,
    calibration: Calibration | None = None,
    weight: float = 1.0,
) -> float:
    """Elo-подобное обновление способности с учётом калибровки задания."""
    current = _clamp(float(theta if theta is not None else 0.0), ABILITY_MIN, ABILITY_MAX)
    cal = calibration or Calibration.from_task_difficulty(difficulty)
    probability = predict_correct(current, cal)
    if score is None:
        observed = 1.0 if is_correct else 0.0
    else:
        observed = _clamp(float(score), 0.0, 1.0)
        if not is_correct and observed >= 1.0:
            observed = 0.0
    w = _clamp(float(weight if weight is not None else 1.0), 0.25, 1.0)
    step = ABILITY_K * w * (observed - probability)
    return round(_clamp(current + step, ABILITY_MIN, ABILITY_MAX), 4)


def update_calibration(
    current: Calibration | None,
    *,
    theta_before: float,
    is_correct: bool,
    score: float | None = None,
    difficulty: int = 2,
    response_time_ms: int | None = None,
) -> Calibration:
    """Online-Elo калибровка сложности задания + счётчики попыток.

    ``b' = b + K_b * (p - s)``: если задание решили верно чаще ожидаемого
    (``s=1 > p``), оно считается легче — ``b`` снижается; если чаще ошибаются
    (``s=0 < p``) — ``b`` растёт. ``K_b = 0.25``, ``b ∈ [-3; 3]``.
    """
    base = current or Calibration.from_task_difficulty(difficulty)
    probability = predict_correct(theta_before, base)
    if score is None:
        observed = 1.0 if is_correct else 0.0
    else:
        observed = _clamp(float(score), 0.0, 1.0)
        if not is_correct and observed >= 1.0:
            observed = 0.0
    new_b = _clamp(
        float(base.difficulty_b) + CALIBRATION_K * (probability - observed),
        CALIBRATION_B_MIN,
        CALIBRATION_B_MAX,
    )
    attempts = int(base.attempts_count) + 1
    correct = int(base.correct_count) + (1 if is_correct else 0)
    return Calibration(
        difficulty_b=round(new_b, 4),
        discrimination_a=round(max(0.05, float(base.discrimination_a or 1.0)), 4),
        guessing_c=round(_clamp(float(base.guessing_c or 0.0), 0.0, 0.95), 4),
        attempts_count=attempts,
        correct_count=correct,
    )


def _merge_avg_time(
    *,
    current_avg: float | None,
    attempts: int,
    response_time_ms: int | None,
) -> float | None:
    """Скользящее среднее времени ответа (attempts — уже новое число попыток)."""
    if response_time_ms is None:
        return current_avg
    value = float(max(0, int(response_time_ms)))
    if current_avg is None or attempts <= 1:
        return value
    return (float(current_avg) * (attempts - 1) + value) / attempts


def ability_from_mastery(mastery: float) -> float:
    """Прокси-способность по mastery (для калибровки вне диагностики)."""
    p = _clamp(float(mastery if mastery is not None else 0.5), 0.05, 0.95)
    return round(_clamp(math.log(p / (1.0 - p)), ABILITY_MIN, ABILITY_MAX), 4)


def skill_status(
    mastery: float,
    attempts: int,
    *,
    strong: float = 0.75,
    weak: float = 0.45,
    min_attempts: int = 2,
) -> str:
    """Статус навыка: not_assessed | strong | developing | weak."""
    if int(attempts or 0) <= 0:
        return "not_assessed"
    value = float(mastery if mastery is not None else 0.0)
    if value >= float(strong) and int(attempts or 0) >= max(1, int(min_attempts or 1)):
        return "strong"
    if value >= float(weak):
        return "developing"
    return "weak"


def mean_confidence(values: Iterable[Any]) -> float:
    """Средняя confidence по оценённым навыкам (SkillState/float/строка-цифра)."""
    numbers: list[float] = []
    for item in values or ():
        raw = getattr(item, "confidence", item)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value == value:
            numbers.append(_clamp(value, 0.0, 1.0))
    if not numbers:
        return 0.0
    return round(sum(numbers) / len(numbers), 4)


def early_stop_reason(
    answered_count: int,
    assessed_confidences: Sequence[Any] | Mapping[str, Any] | None = None,
    *,
    max_questions: int = MAX_QUESTIONS,
    min_answers: int = EARLY_STOP_MIN_ANSWERS,
    min_skills: int = EARLY_STOP_MIN_SKILLS,
    confidence_threshold: float = EARLY_STOP_MEAN_CONFIDENCE,
) -> str | None:
    """Вернуть stop_reason или None.

    * ``max_questions`` — достигнут лимит вопросов;
    * ``confidence`` — ответов >= 8, оценено >= 6 навыков и средняя confidence
      по ним >= 0.78;
    * иначе None (продолжаем).
    """
    try:
        answered = int(answered_count or 0)
    except (TypeError, ValueError):
        answered = 0
    if answered >= int(max_questions):
        return "max_questions"

    items: list[Any]
    if assessed_confidences is None:
        items = []
    elif isinstance(assessed_confidences, Mapping):
        # Для SkillState учитываем только оценённые (attempts > 0).
        items = []
        for value in assessed_confidences.values():
            attempts = getattr(value, "attempts", None)
            if attempts is not None and int(attempts or 0) <= 0:
                continue
            items.append(value)
    else:
        items = list(assessed_confidences)

    assessed_count = len(items)
    if (
        answered >= int(min_answers)
        and assessed_count >= int(min_skills)
        and mean_confidence(items) >= float(confidence_threshold)
    ):
        return "confidence"
    return None


# ---------------------------------------------------------------------------
# Результаты записи доказательств
# ---------------------------------------------------------------------------
@dataclass
class SkillEvidence:
    skill_id: int
    skill_code: str
    mastery: float
    confidence: float
    attempts: int
    correct: int
    weight: float
    source: str
    is_primary: bool = True
    history_id: uuid.UUID | None = None


@dataclass
class EvidenceOutcome:
    """Что изменилось после record_skill_evidence."""

    recorded: bool
    task_id: uuid.UUID | None = None
    skills: list[SkillEvidence] = field(default_factory=list)
    evidence_weight: float = 0.0
    ability_estimate: float = 0.0
    theta_before: float = 0.0
    calibration: Calibration | None = None
    reason: str = ""


# ---------------------------------------------------------------------------
# KnowledgeEstimator: запись в БД
# ---------------------------------------------------------------------------
class KnowledgeEstimator:
    """Гибридный оценщик знаний; методы записи работают в переданной сессии."""

    def __init__(self, graph: SkillGraph | None = None) -> None:
        self.graph = graph

    # -- удобные алиасы чистых функций -------------------------------------
    predict_correct = staticmethod(predict_correct)
    evidence_weight = staticmethod(evidence_weight)
    update_mastery = staticmethod(update_mastery)
    update_ability = staticmethod(update_ability)
    update_calibration = staticmethod(update_calibration)
    skill_status = staticmethod(skill_status)
    early_stop_reason = staticmethod(early_stop_reason)

    async def record_evidence(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        task_id: uuid.UUID,
        *,
        is_correct: bool,
        score: float = 1.0,
        score_override: float | None = None,
        source: str = "attempt",
        response_time_ms: int | None = None,
        hints_used: int = 0,
        ability_estimate: float | None = None,
        now: datetime | None = None,
        task: Any | None = None,
        graph: SkillGraph | None = None,
    ) -> EvidenceOutcome:
        """Обновить mastery по навыкам задания, историю и калибровку.

        * ``ability_estimate`` — способность *до* ответа (диагностика передаёт
          ``session.ability_estimate``); вне диагностики вычисляется прокси по
          mastery первичного навыка.
        * ``score_override`` — частичный балл Evaluator (0..1), если есть.
        * Не коммитит; делает flush.
        """
        from app.models import (
            QuestionCalibration,
            SkillMastery,
            SkillMasteryHistory,
            Task,
        )

        moment = now or utcnow()
        task_row = task if task is not None else await db.get(Task, task_id)
        if task_row is None:
            return EvidenceOutcome(recorded=False, task_id=task_id, reason="task_not_found")

        if source not in EVIDENCE_SOURCES:
            source = "attempt"
        graph = graph or self.graph
        if graph is None:
            graph = await load_skill_graph(
                db,
                exam_type=getattr(task_row, "exam_type", None),
                subject_code=getattr(task_row, "subject_code", "math") or "math",
            )
        links = [link for link in graph.links_for_task(str(task_row.id)) if link.weight > 0]

        # Если граф не засеян/задание не привязано — всё равно обновляем
        # калибровку задания (она не зависит от навыков) и не ломаем поток.
        primary_link = next((l for l in links if l.is_primary), links[0]) if links else None

        skill_ids = [link.skill_id for link in links if link.skill_id is not None]
        rows = []
        if skill_ids:
            rows = list(
                (
                    await db.scalars(
                        select(SkillMastery).where(
                            SkillMastery.user_id == user_id,
                            SkillMastery.skill_id.in_(skill_ids),
                        )
                    )
                ).all()
            )
        rows_by_skill = {int(row.skill_id): row for row in rows}
        primary_row = (
            rows_by_skill.get(int(primary_link.skill_id))
            if primary_link is not None and primary_link.skill_id is not None
            else None
        )

        if ability_estimate is not None:
            theta_before = _clamp(float(ability_estimate), ABILITY_MIN, ABILITY_MAX)
        else:
            theta_before = ability_from_mastery(
                primary_row.mastery if primary_row is not None else 0.5
            )

        score_value = score_override if score_override is not None else score
        base_weight = float(primary_link.weight or 1.0) if primary_link is not None else 1.0
        evidence_base = evidence_weight(
            response_time_ms=response_time_ms,
            hints_used=hints_used,
            base_weight=base_weight,
        )

        updated: list[SkillEvidence] = []
        history_pairs: list[tuple[SkillEvidence, Any]] = []
        for link in links:
            if link.skill_id is None:
                continue
            skill_node = graph.get(link.skill_code)
            if skill_node is None:
                continue
            row = rows_by_skill.get(int(link.skill_id))
            creating = row is None
            if creating:
                row = SkillMastery(
                    user_id=user_id,
                    skill_id=int(link.skill_id),
                    mastery=0.5,
                    confidence=0.0,
                    attempts=0,
                    correct=0,
                )
                db.add(row)
                rows_by_skill[int(link.skill_id)] = row
            old_mastery = float(row.mastery if row.mastery is not None else 0.5)
            old_confidence = float(row.confidence if row.confidence is not None else 0.0)
            old_attempts = int(row.attempts or 0)
            weight = evidence_weight(
                response_time_ms=response_time_ms,
                hints_used=hints_used,
                base_weight=float(link.weight or 1.0),
            )
            new_mastery, new_confidence = update_mastery(
                mastery=old_mastery,
                confidence=old_confidence,
                attempts=old_attempts,
                is_correct=bool(is_correct),
                weight=weight,
            )
            row.mastery = new_mastery
            row.confidence = new_confidence
            row.attempts = old_attempts + 1
            row.correct = int(row.correct or 0) + (1 if is_correct else 0)
            row.last_assessed_at = moment
            row.updated_at = moment

            history = SkillMasteryHistory(
                user_id=user_id,
                skill_id=int(link.skill_id),
                mastery=new_mastery,
                confidence=new_confidence,
                source=source,
                created_at=moment,
            )
            db.add(history)
            evidence = SkillEvidence(
                skill_id=int(link.skill_id),
                skill_code=link.skill_code,
                mastery=new_mastery,
                confidence=new_confidence,
                attempts=int(row.attempts),
                correct=int(row.correct),
                weight=weight,
                source=source,
                is_primary=bool(link.is_primary),
                history_id=None,
            )
            updated.append(evidence)
            history_pairs.append((evidence, history))

        # -- калибровка задания (один раз на задание) ----------------------
        calibration_row = await db.get(QuestionCalibration, task_row.id)
        current_cal = (
            Calibration(
                difficulty_b=float(calibration_row.difficulty_b or 0.0),
                discrimination_a=float(calibration_row.discrimination_a or 1.0),
                guessing_c=float(calibration_row.guessing_c or 0.0),
                attempts_count=int(calibration_row.attempts_count or 0),
                correct_count=int(calibration_row.correct_count or 0),
            )
            if calibration_row is not None
            else Calibration.from_task_difficulty(int(getattr(task_row, "difficulty", 2) or 2))
        )
        new_cal = update_calibration(
            current_cal,
            theta_before=theta_before,
            is_correct=bool(is_correct),
            score=score_value,
            difficulty=int(getattr(task_row, "difficulty", 2) or 2),
            response_time_ms=response_time_ms,
        )
        if calibration_row is None:
            calibration_row = QuestionCalibration(task_id=task_row.id)
            db.add(calibration_row)
        calibration_row.difficulty_b = new_cal.difficulty_b
        calibration_row.discrimination_a = new_cal.discrimination_a
        calibration_row.guessing_c = new_cal.guessing_c
        calibration_row.attempts_count = new_cal.attempts_count
        calibration_row.correct_count = new_cal.correct_count
        old_avg = calibration_row.avg_time_ms
        new_avg = _merge_avg_time(
            current_avg=float(old_avg) if old_avg is not None else None,
            attempts=new_cal.attempts_count,
            response_time_ms=response_time_ms,
        )
        if response_time_ms is not None:
            calibration_row.avg_time_ms = new_avg
        calibration_row.calibration_version = "elo-v1"
        calibration_row.updated_at = moment

        await db.flush()

        for evidence, history_row in history_pairs:
            evidence.history_id = getattr(history_row, "id", None)

        return EvidenceOutcome(
            recorded=True,
            task_id=task_row.id,
            skills=updated,
            evidence_weight=evidence_base,
            ability_estimate=theta_before,
            theta_before=theta_before,
            calibration=new_cal,
            reason="ok" if updated else "calibration_only",
        )


# ---------------------------------------------------------------------------
# Публичный helper для обычных попыток / тьютора
# ---------------------------------------------------------------------------
async def record_skill_evidence(
    db: AsyncSession,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    is_correct: bool,
    score: float = 1.0,
    source: str = "attempt",
    response_time_ms: int | None = None,
    hints_used: int = 0,
    *,
    score_override: float | None = None,
    ability_estimate: float | None = None,
    now: datetime | None = None,
    graph: SkillGraph | None = None,
    estimator: KnowledgeEstimator | None = None,
) -> EvidenceOutcome:
    """Публичный helper: обновить skill_mastery/калибровки по попытке.

    Вызывать после успешной проверки ответа в ``record_task_attempt`` /
    tutor-потоке::

        await record_skill_evidence(
            db, user.id, task.id, is_correct=outcome.is_correct,
            score=outcome.score, source="attempt",
            response_time_ms=task_attempt.response_time_ms,
            hints_used=hints_used,
        )

    Не коммитит (делает flush) — транзакцией управляет вызывающий. Отсутствие
    связей задания с навыками не роняет основной поток: калибровка задания
    всё равно обновляется (``EvidenceOutcome(recorded=True,
    reason='calibration_only')``); если задание не найдено —
    ``recorded=False, reason='task_not_found'``.
    """
    engine = estimator or KnowledgeEstimator(graph)
    return await engine.record_evidence(
        db,
        user_id,
        task_id,
        is_correct=is_correct,
        score=score,
        score_override=score_override,
        source=source,
        response_time_ms=response_time_ms,
        hints_used=hints_used,
        ability_estimate=ability_estimate,
        now=now,
        graph=graph,
    )


# ---------------------------------------------------------------------------
# Материализация knowledge_map и сбор confidence для early-stop
# ---------------------------------------------------------------------------
async def materialize_knowledge_map(
    db: AsyncSession, user_id: uuid.UUID, exam_type: str, subject_code: str = "math"
) -> None:
    """Пересчитать topic-level ``knowledge_map`` существующим сервисом.

    Не коммитит. Нужен, чтобы planner/progress продолжали работать после
    диагностики/попыток; skill_mastery — более тонкий слой поверх.
    """
    from app.services.learning import recompute_knowledge_for_exam

    await recompute_knowledge_for_exam(db, user_id, exam_type, subject_code)


async def load_skill_states(
    db: AsyncSession, user_id: uuid.UUID, graph: SkillGraph
) -> dict[str, SkillState]:
    """Снимок skill_mastery пользователя для выбора вопросов (ключ — code навыка).

    Связываем по коду узла (а не по id), чтобы граф из контента и граф из БД
    были взаимозаменяемы.
    """
    from app.models import SkillMastery, SkillNode

    codes = [node.code for node in graph.skills()]
    if not codes:
        return {}
    rows = (
        await db.execute(
            select(SkillMastery, SkillNode.code)
            .join(SkillNode, SkillNode.id == SkillMastery.skill_id)
            .where(
                SkillMastery.user_id == user_id,
                SkillNode.code.in_(codes),
            )
        )
    ).all()
    by_code = {str(code): row for row, code in rows}
    states: dict[str, SkillState] = {}
    for node in graph.skills():
        row = by_code.get(node.code)
        if row is None or int(row.attempts or 0) <= 0:
            states[node.code] = SkillState(code=node.code)
        else:
            states[node.code] = SkillState(
                code=node.code,
                mastery=float(row.mastery if row.mastery is not None else 0.5),
                confidence=float(row.confidence if row.confidence is not None else 0.0),
                attempts=int(row.attempts or 0),
                correct=int(row.correct or 0),
            )
    return states


async def load_calibrations(
    db: AsyncSession, task_ids: Sequence[uuid.UUID | str]
) -> dict[str, Calibration]:
    """Снимок question_calibrations по task_id (строковые ключи)."""
    from app.models import QuestionCalibration

    if not task_ids:
        return {}
    parsed: list[uuid.UUID] = []
    for value in task_ids:
        try:
            parsed.append(value if isinstance(value, uuid.UUID) else uuid.UUID(str(value)))
        except (ValueError, TypeError, AttributeError):
            continue
    if not parsed:
        return {}
    rows = (
        await db.scalars(
            select(QuestionCalibration).where(QuestionCalibration.task_id.in_(parsed))
        )
    ).all()
    return {
        str(row.task_id): Calibration(
            difficulty_b=float(row.difficulty_b or 0.0),
            discrimination_a=float(row.discrimination_a or 1.0),
            guessing_c=float(row.guessing_c or 0.0),
            attempts_count=int(row.attempts_count or 0),
            correct_count=int(row.correct_count or 0),
        )
        for row in rows
    }


async def assessed_skill_confidences(
    db: AsyncSession, *, user_id: uuid.UUID, session_id: uuid.UUID
) -> list[float]:
    """Confidence навыков, оценённых *в этой диагностике* (по primary skill).

    Берём skill_id из ответов diagnostic_question_history (answered_at не NULL)
    и текущие значения skill_mastery по ним. Используется для early-stop
    «средняя confidence по оценённым навыкам >= 0.78 и >= 6 навыков».
    """
    from app.models import DiagnosticQuestionHistory, SkillMastery

    rows = (
        await db.scalars(
            select(DiagnosticQuestionHistory).where(
                DiagnosticQuestionHistory.session_id == session_id,
                DiagnosticQuestionHistory.answered_at.is_not(None),
                DiagnosticQuestionHistory.skill_id.is_not(None),
            )
        )
    ).all()
    skill_ids = sorted({int(row.skill_id) for row in rows if row.skill_id is not None})
    if not skill_ids:
        return []
    mastery_rows = (
        await db.scalars(
            select(SkillMastery).where(
                SkillMastery.user_id == user_id,
                SkillMastery.skill_id.in_(skill_ids),
            )
        )
    ).all()
    by_id = {int(row.skill_id): row for row in mastery_rows}
    confidences: list[float] = []
    for skill_id in skill_ids:
        row = by_id.get(skill_id)
        confidences.append(float(row.confidence) if row is not None else 0.0)
    return confidences


__all__ = [
    "ABILITY_K",
    "CALIBRATION_K",
    "CONFIDENCE_K",
    "EARLY_STOP_MEAN_CONFIDENCE",
    "EARLY_STOP_MIN_ANSWERS",
    "EARLY_STOP_MIN_SKILLS",
    "EVIDENCE_SOURCES",
    "EvidenceOutcome",
    "GUESS",
    "KnowledgeEstimator",
    "MAX_QUESTIONS",
    "SLIP",
    "SkillEvidence",
    "ability_from_mastery",
    "assessed_skill_confidences",
    "confidence_from_weight",
    "early_stop_reason",
    "evidence_weight",
    "load_calibrations",
    "load_skill_states",
    "materialize_knowledge_map",
    "mean_confidence",
    "record_skill_evidence",
    "skill_status",
    "update_ability",
    "update_calibration",
    "update_mastery",
    "weight_from_confidence",
]
