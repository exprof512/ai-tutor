"""Verification для сообщений тьютора и ось ``explanation_quality``.

Правила честности (docs/EXTENSION_SPEC.md §2.6):

* подсказка/объяснение/решение из проверенного авторского контента задания
  (эталон, ``solution``, ``concept_explanation``, ``hint_ladder``) →
  ``explanation_quality.status='verified_by_reference'``, confidence 0.9,
  method ``reference_answer``/``rule_based``;
* текст из проверенного RAG-источника → ``verified_by_reference``, method
  ``rag_source``; верхнеуровневый method ``rag_source`` даёт подпись
  «Подтверждено учебным источником»;
* AI-сгенерированный текст → ``explanation_quality.status='ai_generated'``,
  confidence ≤ 0.6, верхнеуровневый method ``ai_review``, подпись «Оценено AI»;
  AI-объяснение никогда не получает 100% и не называется проверенным по эталону;
* если объяснение не оценивалось → ``not_assessed`` (confidence None).
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from app.schemas.verification import (
    AI_CONFIDENCE_CAP_INDEPENDENT,
    AI_EXPLANATION_CONFIDENCE,
    CURATED_EXPLANATION_CONFIDENCE,
    PROGRAMMATIC_CONFIDENCE,
    REFERENCE_CONFIDENCE,
    AnswerCorrectnessDimension,
    CriteriaComplianceDimension,
    ExplanationQualityDimension,
    VerificationDimensions,
    VerificationResultOut,
    VerificationSourceOut,
    VERIFICATION_METHODS,
    status_label_for_method,
)

__all__ = [
    "ai_message_verification",
    "build_message_verification",
    "curated_message_verification",
    "explanation_quality_for",
    "with_explanation_quality",
    "with_explanation_quality_dict",
]

_CURATED_NOTE = (
    "Объяснение/подсказка взяты из проверенного авторского контента задания "
    "(эталон, решение или лестница подсказок); качество подтверждено учебным источником."
)
_AI_NOTE = (
    "Текст сгенерирован AI и не подтверждён эталонным ответом; "
    "оценка качества объяснения ограничена и не является 100% проверкой."
)
_RAG_NOTE = "Объяснение опирается на проверенный учебный источник (RAG-корпус ЭкзамТьютор)."
_NOT_ASSESSED_NOTE = "Объяснение не оценивалось."

_DEFAULT_CONFIDENCE: dict[str, float] = {
    "official_reference": REFERENCE_CONFIDENCE,
    "reference_answer": REFERENCE_CONFIDENCE,
    "programmatic": PROGRAMMATIC_CONFIDENCE,
    "rule_based": 0.90,
    "rag_source": 0.90,
    "ai_review": AI_EXPLANATION_CONFIDENCE,
    "manual_review": 1.0,
    "unverified": 0.0,
}

_DEFAULT_LEVEL: dict[str, int | None] = {
    "official_reference": 1,
    "reference_answer": 1,
    "programmatic": 2,
    "rule_based": 3,
    "rag_source": 3,
    "ai_review": 4,
    "manual_review": 5,
    "unverified": None,
}


def explanation_quality_for(
    source: str | None = None,
    *,
    status: str | None = None,
    confidence: float | None = None,
    method: str | None = None,
    note: str | None = None,
) -> ExplanationQualityDimension:
    """Построить ось ``explanation_quality`` по происхождению объяснения.

    ``source``: ``curated``/``task_content``, ``rag``, ``ai``, ``manual``,
    ``none``. Либо явный ``status``. Confidence жёстко ограничивается:
    AI-объяснение ≤ 0.6, подтверждённое эталоном ≤ 0.9, manual_review = 1.0.
    """
    resolved = (status or "").strip().lower()
    source_key = (source or "").strip().lower()
    if not resolved:
        if source_key in {"curated", "task_content", "task", "authored", "reference", "solution", "hint"}:
            resolved = "verified_by_reference"
            method = method or "reference_answer"
            note = note or _CURATED_NOTE
            if confidence is None:
                confidence = CURATED_EXPLANATION_CONFIDENCE
        elif source_key in {"rag", "rag_source", "source", "retrieval"}:
            resolved = "verified_by_reference"
            method = method or "rag_source"
            note = note or _RAG_NOTE
            if confidence is None:
                confidence = CURATED_EXPLANATION_CONFIDENCE
        elif source_key in {"ai", "ai_generated", "llm", "tutor", "generated"}:
            resolved = "ai_generated"
            method = method or "ai_review"
            note = note or _AI_NOTE
            if confidence is None:
                confidence = AI_EXPLANATION_CONFIDENCE
        elif source_key in {"manual", "expert", "manual_review"}:
            resolved = "manual_review"
            method = method or "manual_review"
            note = note or "Объяснение проверено экспертом."
            if confidence is None:
                confidence = 1.0
        else:
            resolved = "not_assessed"
            method = method or None
            note = note or _NOT_ASSESSED_NOTE
            confidence = None
    else:
        note = note or (
            _AI_NOTE
            if resolved == "ai_generated"
            else _CURATED_NOTE
            if resolved == "verified_by_reference"
            else _NOT_ASSESSED_NOTE
            if resolved == "not_assessed"
            else "Объяснение проверено экспертом."
        )
        if confidence is None:
            if resolved == "ai_generated":
                confidence = AI_EXPLANATION_CONFIDENCE
            elif resolved == "verified_by_reference":
                confidence = CURATED_EXPLANATION_CONFIDENCE
            elif resolved == "manual_review":
                confidence = 1.0
            else:
                confidence = None

    # Страховка от overclaim (дублирует validator Pydantic).
    if confidence is not None:
        if resolved == "ai_generated":
            confidence = min(max(float(confidence), 0.0), AI_CONFIDENCE_CAP_INDEPENDENT)
        elif resolved == "verified_by_reference":
            confidence = min(max(float(confidence), 0.0), CURATED_EXPLANATION_CONFIDENCE)
        elif resolved == "manual_review":
            confidence = min(max(float(confidence), 0.0), 1.0)
        else:
            confidence = min(max(float(confidence), 0.0), 1.0)

    return ExplanationQualityDimension(
        status=resolved,  # type: ignore[arg-type]
        confidence=confidence,
        method=method,
        note=note,
    )


def _coerce_explanation_quality(value: Any) -> ExplanationQualityDimension | None:
    if value is None:
        return None
    if isinstance(value, ExplanationQualityDimension):
        return value
    if isinstance(value, str):
        return explanation_quality_for(status=value)
    if isinstance(value, Mapping):
        data = dict(value)
        status = data.pop("status", None)
        if status is None:
            return explanation_quality_for(
                source=data.pop("source", None),
                confidence=data.pop("confidence", None),
                method=data.pop("method", None),
                note=data.pop("note", None),
            )
        return explanation_quality_for(
            status=str(status),
            confidence=data.pop("confidence", None),
            method=data.pop("method", None),
            note=data.pop("note", None),
        )
    return None


def _coerce_source(item: Any) -> VerificationSourceOut:
    if isinstance(item, VerificationSourceOut):
        return item
    if isinstance(item, str):
        return VerificationSourceOut(kind="source", label=item[:500])
    if isinstance(item, Mapping):
        kind = str(item.get("kind") or "source").strip() or "source"
        label = str(item.get("label") or item.get("title") or "Источник").strip() or "Источник"
        url = item.get("url")
        return VerificationSourceOut(kind=kind[:64], label=label[:500], url=str(url) if url else None)
    return VerificationSourceOut(kind="source", label=str(item)[:500])


def _coerce_sources(items: Iterable[Any] | None) -> list[VerificationSourceOut]:
    if not items:
        return []
    return [_coerce_source(item) for item in items]


def _clamp_confidence(method: str, confidence: float | None) -> float:
    if confidence is None:
        confidence = _DEFAULT_CONFIDENCE.get(method, 0.0)
    confidence = min(max(float(confidence), 0.0), 1.0)
    if method == "ai_review":
        return min(confidence, AI_CONFIDENCE_CAP_INDEPENDENT)
    if method == "unverified":
        return 0.0
    if method in {"rule_based", "rag_source"}:
        return min(confidence, 0.9)
    if method in {"official_reference", "reference_answer"}:
        return min(confidence, 0.95)
    if method == "programmatic":
        return min(confidence, PROGRAMMATIC_CONFIDENCE)
    return confidence


def build_message_verification(
    method: str,
    *,
    is_correct: bool = True,
    confidence: float | None = None,
    reference_answer: str | None = None,
    explanation: str = "",
    sources: Iterable[Any] | None = None,
    warnings: Iterable[str] | None = None,
    explanation_quality: Any = None,
    criteria: Any | None = None,
    criteria_status: str | None = None,
    criteria_note: str | None = None,
    requires_manual_review: bool | None = None,
    verification_level: int | None = None,
    status_label: str | None = None,
) -> VerificationResultOut:
    """Собрать ``VerificationResultOut`` для сообщения тьютора (подсказка/решение/оценка).

    ``method`` — метод проверки сообщения. Для информационных сообщений
    (подсказка без вердикта по ответу) ``is_correct`` трактуется как «содержимое
    принято/не противоречит эталону», а не как оценка ответа ученика.
    """
    if method not in VERIFICATION_METHODS:
        raise ValueError(f"Неизвестный метод проверки: {method!r}")
    resolved_confidence = _clamp_confidence(method, confidence)

    if explanation_quality is None:
        if method == "ai_review":
            quality = explanation_quality_for(source="ai")
        elif method == "manual_review":
            quality = explanation_quality_for(source="manual")
        elif method == "unverified":
            quality = explanation_quality_for(status="not_assessed")
        else:
            quality = explanation_quality_for(
                source="rag" if method == "rag_source" else "curated",
                method=method,
            )
            quality.confidence = min(quality.confidence or CURATED_EXPLANATION_CONFIDENCE, CURATED_EXPLANATION_CONFIDENCE)
    else:
        quality = _coerce_explanation_quality(explanation_quality)
        if quality is None:
            quality = explanation_quality_for(status="not_assessed")

    if criteria_status is None:
        if criteria is None:
            criteria_status = "not_applicable"
        else:
            criteria_status = "manual_review"
    criteria_dim = CriteriaComplianceDimension(
        status=criteria_status,  # type: ignore[arg-type]
        criteria=criteria,
        note=criteria_note
        or (
            "Критерии не заданы; проверяется только итоговый ответ."
            if criteria_status == "not_applicable"
            else "Критерии требуют проверки экспертом."
        ),
    )

    if requires_manual_review is None:
        requires_manual_review = method == "unverified"
    level = verification_level if verification_level is not None else _DEFAULT_LEVEL.get(method)
    label = status_label or status_label_for_method(method)

    warnings_list = [str(item) for item in warnings] if warnings else []
    return VerificationResultOut(
        is_correct=bool(is_correct),
        confidence=resolved_confidence,
        verification_method=method,  # type: ignore[arg-type]
        verification_level=level,
        reference_answer=reference_answer,
        explanation=explanation or "",
        sources=_coerce_sources(sources),
        warnings=warnings_list,
        status_label=label,
        dimensions=VerificationDimensions(
            answer_correctness=AnswerCorrectnessDimension(
                is_correct=bool(is_correct),
                confidence=resolved_confidence,
                method=method,  # type: ignore[arg-type]
                label=label,
            ),
            explanation_quality=quality,
            criteria_compliance=criteria_dim,
        ),
        requires_manual_review=bool(requires_manual_review),
    )


def curated_message_verification(
    *,
    kind: str = "hint",
    explanation: str = "",
    reference_answer: str | None = None,
    sources: Iterable[Any] | None = None,
    warnings: Iterable[str] | None = None,
    confidence: float | None = None,
    rag: bool = False,
    criteria: Any | None = None,
    is_correct: bool = True,
) -> VerificationResultOut:
    """Подсказка/объяснение/решение из проверенного учебного контента.

    ``kind='solution'`` → method ``reference_answer`` (эталонное решение),
    иначе/``rag=True`` → ``rule_based``/``rag_source`` («Подтверждено учебным
    источником»). ``explanation_quality`` — ``verified_by_reference``, 0.9.
    """
    if rag:
        method = "rag_source"
        default_confidence = 0.90
        default_sources = [
            {"kind": "rag_source", "label": "Проверенный учебный источник ЭкзамТьютор (RAG)", "url": None}
        ]
    elif kind == "solution":
        method = "reference_answer"
        default_confidence = REFERENCE_CONFIDENCE
        default_sources = [
            {"kind": "reference_answer", "label": "Эталонное решение задания ЭкзамТьютор", "url": None}
        ]
    else:
        method = "rule_based"
        default_confidence = 0.90
        default_sources = [
            {"kind": "task_content", "label": "Проверенный авторский контент задания ЭкзамТьютор", "url": None}
        ]
    return build_message_verification(
        method,
        is_correct=is_correct,
        confidence=confidence if confidence is not None else default_confidence,
        reference_answer=reference_answer,
        explanation=explanation,
        sources=list(sources) if sources is not None else default_sources,
        warnings=warnings,
        explanation_quality=explanation_quality_for(
            source="rag" if rag else "curated",
            method=method,
        ),
        criteria=criteria,
        criteria_status="not_applicable" if criteria is None else "manual_review",
    )


def ai_message_verification(
    *,
    explanation: str = "",
    is_correct: bool = True,
    confidence: float = AI_EXPLANATION_CONFIDENCE,
    sources: Iterable[Any] | None = None,
    warnings: Iterable[str] | None = None,
    provider: str | None = None,
    model: str | None = None,
    requires_manual_review: bool = False,
) -> VerificationResultOut:
    """AI-сгенерированная подсказка/объяснение: «Оценено AI», никогда не 100%.

    ``explanation_quality.status='ai_generated'``, confidence ≤ 0.6; общая
    уверенность также ≤ 0.6. ``is_correct`` здесь — «AI-оценка не возражает
    против содержания», а не вердикт по ответу ученика.
    """
    caps = AI_CONFIDENCE_CAP_INDEPENDENT
    resolved_confidence = min(max(float(confidence), 0.0), caps)
    label = f"AI-подсказка ({provider}/{model})" if provider or model else "AI-сгенерированный текст тьютора"
    default_sources = [{"kind": "ai_review", "label": label, "url": None}]
    quality = explanation_quality_for(
        source="ai",
        confidence=min(resolved_confidence, caps),
        method="ai_review",
    )
    return build_message_verification(
        "ai_review",
        is_correct=is_correct,
        confidence=resolved_confidence,
        explanation=explanation,
        sources=list(sources) if sources is not None else default_sources,
        warnings=warnings,
        explanation_quality=quality,
        requires_manual_review=requires_manual_review,
    )


def with_explanation_quality(
    result: VerificationResultOut,
    *,
    source: str,
    note: str | None = None,
) -> VerificationResultOut:
    """Вернуть копию результата с переопределённой осью explanation_quality.

    Удобно, когда вердикт по ответу уже получен ``verify_task_answer``, но
    текст сообщения тьютора сгенерирован AI: ``with_explanation_quality(result,
    source='ai')`` выставит ``ai_generated`` (≤0.6), не меняя вердикт.
    """
    quality = explanation_quality_for(source=source, note=note)
    return result.model_copy(
        update={
            "dimensions": result.dimensions.model_copy(
                update={"explanation_quality": quality}
            )
        }
    )


def with_explanation_quality_dict(
    data: Mapping[str, Any] | VerificationResultOut,
    *,
    source: str,
    note: str | None = None,
) -> dict[str, Any]:
    """То же для JSON-dict (``TutorMessage.verification``): вернуть новый dict.

    ``source='ai'`` → ``explanation_quality.status='ai_generated'`` (≤0.6);
    ``source='curated'``/``'rag'`` → ``verified_by_reference`` (0.9).
    Вердикт по ответу и остальные оси не меняются.
    """
    result = data if isinstance(data, VerificationResultOut) else VerificationResultOut.model_validate(dict(data))
    return with_explanation_quality(result, source=source, note=note).to_dict()
