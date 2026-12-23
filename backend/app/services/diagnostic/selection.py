"""Адаптивный подбор следующего задания диагностики.

Чистый алгоритм (без БД): ``QuestionSelectionEngine.select(context)``.

Идея:
* сначала — базовые навыки без обязательных предпосылок (``prerequisite=0``);
* дальше — только навыки, у которых обязательные prerequisite освоены
  (``mastery >= weak`` и есть хотя бы одна попытка); recommended-рёбра не гейтят;
* после верного ответа цель по сложности растёт (``ability`` уже выросла,
  плюс бонус за более сложное задание), после ошибки — снижается, а приоритет
  получают prerequisite-навыки проблемного задания или другое доступное задание
  (повторов нет);
* прогноз вероятности верного ответа — 3PL-подобная логистическая модель по
  калибровке задания (``difficulty_b``/``discrimination_a``/``guessing_c``),
  информативность — ожидаемая информативность ответа H(p) в битах (0..1,
  максимум при p≈0.5; это ожидаемый прирост информации о латентном навыке);
* детерминированный seed (id сессии) задаёт небольшой tie-break, поэтому
  одинаковые ответы при одинаковом seed дают одинаковый порядок, а разные
  сессии могут начинать с разных базовых навыков;
* если готовых кандидатов нет — fallback на оставшиеся неспрошенные задания
  (при ошибке — сначала на prerequisite-навыки проблемного задания).
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from app.services.diagnostic.skill_graph import SkillGraph, SkillNodeData

# ---------------------------------------------------------------------------
# Константы
# ---------------------------------------------------------------------------
ABILITY_MIN = -2.5
ABILITY_MAX = 2.5
DEFAULT_WEAK_THRESHOLD = 0.45
FOUNDATIONAL_MAX_DIFFICULTY = 2

#: Вес tie-break-джиттера (детерминированный, из seed и task_id).
JITTER_WEIGHT = 0.08


# ---------------------------------------------------------------------------
# Входные / выходные структуры
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SkillState:
    """Текущее состояние навыка пользователя (снимок из skill_mastery)."""

    code: str
    mastery: float = 0.5
    confidence: float = 0.0
    attempts: int = 0
    correct: int = 0

    @property
    def assessed(self) -> bool:
        return self.attempts > 0


@dataclass(frozen=True)
class Calibration:
    """Калибровка задания (question_calibrations)."""

    difficulty_b: float = 0.0
    discrimination_a: float = 1.0
    guessing_c: float = 0.0
    attempts_count: int = 0
    correct_count: int = 0

    @classmethod
    def from_task_difficulty(cls, difficulty: int) -> "Calibration":
        """Начальная сложность в логитах по статической трудности 1..5."""
        return cls(difficulty_b=round((float(difficulty) - 3.0) * 0.8, 4))

    @classmethod
    def from_row(cls, row: Any) -> "Calibration":
        return cls(
            difficulty_b=float(getattr(row, "difficulty_b", 0.0) or 0.0),
            discrimination_a=float(getattr(row, "discrimination_a", 1.0) or 1.0),
            guessing_c=float(getattr(row, "guessing_c", 0.0) or 0.0),
            attempts_count=int(getattr(row, "attempts_count", 0) or 0),
            correct_count=int(getattr(row, "correct_count", 0) or 0),
        )


@dataclass(frozen=True)
class SelectionCandidate:
    """Задание-кандидат: task_id + первичный навык + статическая сложность."""

    task_id: str
    skill_code: str | None = None
    difficulty: int = 2
    exam_number: int = 0
    topic_id: int | None = None


@dataclass(frozen=True)
class LastAnswer:
    """Итог предыдущего ответа (для реакции на верно/неверно)."""

    task_id: str
    skill_code: str | None
    is_correct: bool
    difficulty: int = 2


@dataclass(frozen=True)
class SelectionContext:
    """Всё, что нужно движку для выбора следующего задания."""

    candidates: Sequence[SelectionCandidate]
    states: Mapping[str, SkillState] = field(default_factory=dict)
    calibrations: Mapping[str, Calibration] = field(default_factory=dict)
    asked_task_ids: Sequence[str] = ()
    ability: float = 0.0
    last_answer: LastAnswer | None = None
    seed: str = ""
    question_index: int | None = None


@dataclass(frozen=True)
class SelectionResult:
    """Результат выбора (сохраняется в diagnostic_question_history)."""

    task_id: str
    skill_code: str | None
    skill_id: int | None
    skill_title: str | None
    strategy: str
    reason: str
    predicted_correct_prob: float
    info_gain: float
    ability_before: float
    target_difficulty: int
    fallback: bool
    candidate_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "skill_code": self.skill_code,
            "skill_id": self.skill_id,
            "skill_title": self.skill_title,
            "strategy": self.strategy,
            "reason": self.reason,
            "predicted_correct_prob": self.predicted_correct_prob,
            "info_gain": self.info_gain,
            "ability_before": self.ability_before,
            "target_difficulty": self.target_difficulty,
            "fallback": self.fallback,
            "candidate_count": self.candidate_count,
        }


# ---------------------------------------------------------------------------
# Математика (детерминированная, без внешних зависимостей)
# ---------------------------------------------------------------------------
def _clamp(value: float, low: float, high: float) -> float:
    if value != value:  # NaN
        return low
    return max(low, min(high, value))


def sigmoid(x: float) -> float:
    """Численно устойчивая логистическая функция."""
    value = _clamp(float(x), -60.0, 60.0)
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    z = math.exp(value)
    return z / (1.0 + z)


def predict_correct(
    ability: float,
    calibration: Calibration | None = None,
    *,
    difficulty: int | None = None,
) -> float:
    """Вероятность верного ответа по 3PL-подобной модели.

    ``p = c + (1 - c) * sigmoid(a * (theta - b))``; при отсутствии калибровки
    ``b = (difficulty - 3) * 0.8``, ``a = 1``, ``c = 0``.
    """
    if calibration is None:
        base_b = (float(difficulty if difficulty is not None else 3) - 3.0) * 0.8
        calibration = Calibration(difficulty_b=base_b)
    a = max(0.05, float(calibration.discrimination_a or 1.0))
    c = _clamp(float(calibration.guessing_c or 0.0), 0.0, 0.95)
    b = float(calibration.difficulty_b or 0.0)
    return _clamp(c + (1.0 - c) * sigmoid(a * (float(ability) - b)), 0.0, 1.0)


def expected_info_gain(probability: float) -> float:
    """Ожидаемая информативность бинарного ответа — энтропия H(p) в битах.

    ``H(p) = -p*log2(p) - (1-p)*log2(1-p)``; диапазон 0..1, максимум при
    ``p = 0.5``. Чем ближе прогноз к 0.5, тем больше информации даст ответ
    (и тем полезнее задание для оценки способности).
    """
    p = _clamp(float(probability), 1e-9, 1.0 - 1e-9)
    entropy = -(p * math.log2(p) + (1.0 - p) * math.log2(1.0 - p))
    return _clamp(entropy, 0.0, 1.0)


def _jitter(seed: str, task_id: str) -> float:
    if not seed:
        return 0.0
    digest = hashlib.sha256(f"{seed}|{task_id}".encode("utf-8")).digest()
    unit = int.from_bytes(digest[:4], "big") / float(2**32)
    return unit * JITTER_WEIGHT


def _target_difficulty(theta: float) -> int:
    value = int(round(3.0 + float(theta) / 0.8))
    return int(_clamp(float(value), 1.0, 5.0))


# ---------------------------------------------------------------------------
# Движок
# ---------------------------------------------------------------------------
class QuestionSelectionEngine:
    """Адаптивный выбор задания. Неизменяемый; безопасен для повторного использования."""

    def __init__(
        self,
        graph: SkillGraph | None = None,
        *,
        weak_threshold: float = DEFAULT_WEAK_THRESHOLD,
    ) -> None:
        self.graph = graph
        self.weak_threshold = float(weak_threshold)

    # -- публичный API -----------------------------------------------------
    def select(self, context: SelectionContext) -> SelectionResult | None:
        """Выбрать следующее задание или ``None``, если кандидатов не осталось."""
        candidates = list(context.candidates or ())
        if not candidates:
            return None
        asked = {str(task_id) for task_id in (context.asked_task_ids or ())}
        candidates = [c for c in candidates if str(c.task_id) not in asked]
        if not candidates:
            return None

        graph = self.graph
        linked: list[SelectionCandidate] = []
        if graph is not None:
            for cand in candidates:
                if cand.skill_code and graph.get(cand.skill_code) is not None:
                    linked.append(cand)
        if graph is None or not linked:
            # Граф не засеян / задания без связей — базовый fallback по темам.
            return self._legacy_select(context, candidates, asked)
        candidates = linked

        theta = _clamp(float(context.ability or 0.0), ABILITY_MIN, ABILITY_MAX)
        question_index = (
            int(context.question_index)
            if context.question_index is not None
            else len(asked)
        )
        states = context.states or {}
        last = context.last_answer
        last_skill = last.skill_code if last is not None else None

        def state_of(code: str) -> SkillState:
            state = states.get(code)
            return state if state is not None else SkillState(code=code)

        def prereq_met(code: str) -> bool:
            state = states.get(code)
            if state is None or state.attempts <= 0:
                return False
            node = graph.get(code)  # type: ignore[union-attr]
            threshold = node.weak_threshold if node is not None else self.weak_threshold
            return float(state.mastery) >= threshold

        def unmet_for(code: str) -> list[str]:
            return [
                prereq
                for prereq in graph.required_prerequisites(code)  # type: ignore[union-attr]
                if not prereq_met(prereq)
            ]

        ready: list[SelectionCandidate] = []
        unmet_by_task: dict[str, list[str]] = {}
        for cand in candidates:
            unmet = unmet_for(str(cand.skill_code))
            unmet_by_task[str(cand.task_id)] = unmet
            if not unmet:
                ready.append(cand)

        # --- выбор пула ---------------------------------------------------
        fallback = False
        strategy = "adaptive"
        if question_index == 0:
            foundational = [
                c
                for c in ready
                if graph.is_foundational(str(c.skill_code))  # type: ignore[union-attr]
                and graph.get(c.skill_code).difficulty <= FOUNDATIONAL_MAX_DIFFICULTY  # type: ignore[union-attr]
            ]
            if foundational:
                pool = foundational
                strategy = "foundational"
            elif ready:
                pool = ready
                strategy = "foundational"
            else:
                pool = candidates
                strategy = "fallback_unasked"
                fallback = True
        elif last is not None and not last.is_correct:
            closure: list[str] = []
            if last_skill and graph.get(last_skill) is not None:
                closure = graph.prerequisite_closure(last_skill)
            remedial_ready = [
                c
                for c in ready
                if c.skill_code == last_skill or c.skill_code in closure
            ]
            if remedial_ready:
                pool = remedial_ready
                if any(c.skill_code in closure for c in remedial_ready):
                    strategy = "remediation_prerequisite"
                else:
                    strategy = "remediation_same_skill"
            elif ready:
                pool = ready
                strategy = "remediation_alternate"
            else:
                fallback = True
                fallback_remedial = [
                    c
                    for c in candidates
                    if c.skill_code == last_skill or c.skill_code in closure
                ]
                if fallback_remedial:
                    pool = fallback_remedial
                    strategy = "fallback_prerequisite"
                else:
                    pool = candidates
                    strategy = "fallback_unasked"
        else:
            if ready:
                pool = ready
                strategy = "growth" if last is not None and last.is_correct else "adaptive"
            else:
                pool = candidates
                strategy = "fallback_unasked"
                fallback = True

        # --- целевая сложность / бонусы ------------------------------------
        target_theta = theta
        if last is not None:
            if last.is_correct:
                target_theta = theta + 0.15
            else:
                target_theta = theta - 0.45

        last_cal = None
        if last is not None:
            last_cal = context.calibrations.get(str(last.task_id)) or Calibration.from_task_difficulty(
                last.difficulty
            )

        scored: list[tuple[float, SelectionCandidate, SelectionResult]] = []
        for cand in pool:
            skill_code = str(cand.skill_code)
            node: SkillNodeData = graph.get(skill_code)  # type: ignore[assignment]
            calibration = context.calibrations.get(str(cand.task_id)) or Calibration.from_task_difficulty(
                cand.difficulty
            )
            p = predict_correct(theta, calibration)
            gain = expected_info_gain(p)
            state = state_of(skill_code)

            score = 0.0
            score += 0.55 * gain
            score -= 0.40 * abs(float(calibration.difficulty_b) - target_theta)

            # Покрытие: неоценённые навыки важнее повторного оценивания.
            if state.attempts == 0:
                score += 0.60
            else:
                score -= 0.40 * min(1.0, float(state.attempts))
                # Уже оценённый навык: чем ниже уверенность в оценке, тем
                # полезнее перепроверить его; слабый mastery — приоритетнее.
                score += 0.20 * (1.0 - _clamp(float(state.confidence), 0.0, 1.0))
                if float(state.mastery) < node.weak_threshold:
                    score += 0.25

            # Базовые навыки в первых вопросах чуть приоритетнее.
            if question_index <= 2 and graph.is_foundational(skill_code):
                score += 0.25

            if last is not None:
                if last.is_correct:
                    if cand.difficulty > last.difficulty:
                        score += 0.22
                    elif cand.difficulty == last.difficulty:
                        score += 0.08
                    if last_cal is not None and calibration.difficulty_b > last_cal.difficulty_b + 0.05:
                        score += 0.12
                else:
                    if cand.difficulty < last.difficulty:
                        score += 0.18
                    elif cand.difficulty == last.difficulty:
                        score += 0.06
                    # Явное предпочтение remedial-навыков.
                    if skill_code == last_skill:
                        score += 0.80
                    elif last_skill and skill_code in graph.prerequisite_closure(last_skill):
                        score += 0.70

            score += _jitter(context.seed, str(cand.task_id))

            reason = self._build_reason(
                strategy=strategy,
                node=node,
                probability=p,
                difficulty=cand.difficulty,
                has_last=last is not None,
            )
            result = SelectionResult(
                task_id=str(cand.task_id),
                skill_code=skill_code,
                skill_id=node.id,
                skill_title=node.title,
                strategy=strategy,
                reason=reason,
                predicted_correct_prob=round(p, 4),
                info_gain=round(gain, 4),
                ability_before=round(theta, 4),
                target_difficulty=_target_difficulty(target_theta),
                fallback=fallback,
                candidate_count=len(pool),
            )
            scored.append((score, cand, result))

        # Детерминированный выбор: score, затем простая сложность, номер, id.
        scored.sort(
            key=lambda item: (
                -round(item[0], 9),
                int(item[1].difficulty),
                int(item[1].exam_number),
                str(item[1].task_id),
            )
        )
        return scored[0][2]

    # -- legacy fallback ---------------------------------------------------
    def _legacy_select(
        self,
        context: SelectionContext,
        candidates: list[SelectionCandidate],
        asked: set[str],
    ) -> SelectionResult | None:
        """Подбор без графа навыков: существующий алгоритм по темам и сложности."""
        from app.services.domain.diagnostics import TaskCandidate, select_next_task

        legacy_candidates = [
            TaskCandidate(
                task_id=str(c.task_id),
                topic_id=int(c.topic_id) if c.topic_id is not None else 0,
                difficulty=int(c.difficulty or 2),
                exam_number=int(c.exam_number or 0),
            )
            for c in candidates
        ]
        chosen = select_next_task(
            legacy_candidates,
            [str(t) for t in (context.asked_task_ids or ())],
            float(context.ability or 0.0),
        )
        if chosen is None:
            return None
        by_id = {str(c.task_id): c for c in candidates}
        cand = by_id.get(str(chosen.task_id))
        if cand is None:  # pragma: no cover - defensive
            return None
        theta = _clamp(float(context.ability or 0.0), ABILITY_MIN, ABILITY_MAX)
        calibration = context.calibrations.get(str(cand.task_id)) or Calibration.from_task_difficulty(
            cand.difficulty
        )
        p = predict_correct(theta, calibration)
        return SelectionResult(
            task_id=str(cand.task_id),
            skill_code=cand.skill_code if cand.skill_code else None,
            skill_id=None,
            skill_title=None,
            strategy="legacy_fallback",
            reason=(
                "Граф навыков для заданий не найден — используется базовый подбор "
                "по темам и сложности (без повторов)."
            ),
            predicted_correct_prob=round(p, 4),
            info_gain=round(expected_info_gain(p), 4),
            ability_before=round(theta, 4),
            target_difficulty=_target_difficulty(theta),
            fallback=True,
            candidate_count=len(candidates),
        )

    # -- тексты ------------------------------------------------------------
    @staticmethod
    def _build_reason(
        *,
        strategy: str,
        node: SkillNodeData,
        probability: float,
        difficulty: int,
        has_last: bool,
    ) -> str:
        title = node.title
        percent = int(round(probability * 100))
        if strategy == "foundational":
            return (
                f"Стартовый базовый навык «{title}» (сложность {difficulty}): "
                f"обязательных предпосылок нет, прогноз верного ответа {percent}%."
            )
        if strategy == "growth":
            return (
                f"Предыдущий ответ верный — повышаем сложность до {difficulty} по навыку "
                f"«{title}»; прогноз верного ответа {percent}%."
            )
        if strategy == "remediation_prerequisite":
            return (
                f"После ошибки возвращаемся к базовому навыку «{title}», от которого зависит "
                f"проблемное задание; сложность {difficulty}, прогноз {percent}%."
            )
        if strategy == "remediation_same_skill":
            return (
                f"После ошибки закрепляем навык «{title}» на другом задании "
                f"(сложность {difficulty}); прогноз {percent}%."
            )
        if strategy == "remediation_alternate":
            return (
                f"После ошибки предлагаем другой доступный навык «{title}» посильной сложности "
                f"{difficulty} — без повтора задания; прогноз {percent}%."
            )
        if strategy == "fallback_prerequisite":
            return (
                f"У проблемного задания остались незакрытые предпосылки — возвращаемся к навыку "
                f"«{title}» (сложность {difficulty})."
            )
        if strategy == "fallback_unasked":
            return (
                f"Доступных по предпосылкам заданий не осталось — берём оставшееся неспрошенное "
                f"задание по навыку «{title}» (сложность {difficulty}); прогноз {percent}%."
            )
        return (
            f"Навык «{title}»: подобран по балансу сложности ({difficulty}) и информативности; "
            f"прогноз верного ответа {percent}%."
        )


__all__ = [
    "ABILITY_MAX",
    "ABILITY_MIN",
    "Calibration",
    "DEFAULT_WEAK_THRESHOLD",
    "FOUNDATIONAL_MAX_DIFFICULTY",
    "JITTER_WEIGHT",
    "LastAnswer",
    "QuestionSelectionEngine",
    "SelectionCandidate",
    "SelectionContext",
    "SelectionResult",
    "SkillState",
    "expected_info_gain",
    "predict_correct",
    "sigmoid",
]
