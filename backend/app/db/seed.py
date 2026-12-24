"""Идемпотентный сид контента ЭкзамТьютор.

Читает ``backend/content/{topics,tasks,rag_documents}.json`` и
``rag_chunks.jsonl``, создаёт/обновляет subjects/exams/topics/tasks/
task_answers/task_sources и rag_documents/rag_chunks. Эмбеддинги и Qdrant
не затрагиваются — индексацией занимается ai-rag (``scripts/ingest_fipi.py``).

Стабильные идентификаторы:
* task UUID = uuid5(NAMESPACE_URL, "https://exam-tutor.local/tasks/{slug}")
* rag_document UUID = uuid5(NAMESPACE_URL, "https://exam-tutor.local/rag/{slug}")
* subject/exam/topic — целочисленные PK; subject/exam фиксированы по коду,
  темы получают id при первой вставке (порядок topics.json) и далее
  находятся по уникальному code.
"""

from __future__ import annotations

import hashlib
import importlib
import inspect
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BACKEND_DIR, get_settings
from app.db.base import utcnow
from app.models import (
    Exam,
    RagChunk,
    RagDocument,
    Subject,
    Task,
    TaskAnswer,
    TaskSource,
    Topic,
)

TASK_NAMESPACE = uuid.NAMESPACE_URL
RAG_NAMESPACE = uuid.NAMESPACE_URL

logger = logging.getLogger(__name__)

# Extension v2: необязательные сидеры, которые вызываются из seed_all,
# если соответствующий модуль уже существует. Каждый сидер обязан быть
# идемпотентным, принимать AsyncSession и НЕ коммитить (только flush) —
# коммитом управляет seed_all. Возвращаемое значение сохраняется в
# SeedReport.extensions. Ошибки не роняют основной сид контента: они
# записываются в report.warnings и лог (частичные изменения откатываются
# до savepoint).
OPTIONAL_EXTENSION_SEEDERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("scripts.seed_billing", ("seed_billing", "seed_plans")),
    ("scripts.seed_skills", ("seed_skills",)),
    ("scripts.seed_verification_rules", ("seed_verification_rules", "seed_verification")),
    ("scripts.seed_admin", ("seed_admin",)),
)

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TOPIC_CODE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
TASK_TYPES = {"single_choice", "short_answer", "open_response"}
ANSWER_FORMATS = {"integer", "decimal", "text", "choice"}
SOURCE_KINDS = {"official_fipi", "exam_tutor_original", "teacher_authored", "user_authored"}
DOCUMENT_KINDS = {
    "official_demo",
    "official_specification",
    "official_codifier",
    "official_criteria",
    "methodical_recommendation",
}
OFFICIAL_URL_PREFIXES = (
    "https://fipi.ru/",
    "https://doc.fipi.ru/",
    "https://oge.fipi.ru/",
    "https://ege.fipi.ru/",
    "https://obrnadzor.gov.ru/",
)

SUBJECTS: tuple[dict[str, Any], ...] = (
    {
        "code": "math",
        "name": "Математика",
        "description": "Алгебра, геометрия, вероятность и статистика",
    },
)
EXAMS: tuple[dict[str, Any], ...] = (
    {
        "code": "oge_math",
        "exam_type": "oge",
        "title": "ОГЭ · Математика",
        "max_primary_score": 31,
        "duration_minutes": 235,
    },
    {
        "code": "ege_math",
        "exam_type": "ege",
        "title": "ЕГЭ · Математика (профиль)",
        "max_primary_score": 32,
        "duration_minutes": 235,
    },
)


class ContentValidationError(ValueError):
    """Ошибка валидации контента при сиде."""


@dataclass
class SeedReport:
    subjects: int = 0
    exams: int = 0
    topics: int = 0
    tasks: int = 0
    task_answers: int = 0
    task_sources: int = 0
    rag_documents: int = 0
    rag_chunks: int = 0
    skipped_rag: bool = False
    extensions: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def task_uuid(slug: str) -> uuid.UUID:
    """Детерминированный UUID задания по slug."""
    return uuid.uuid5(TASK_NAMESPACE, f"https://exam-tutor.local/tasks/{slug}")


def rag_document_uuid(slug: str) -> uuid.UUID:
    return uuid.uuid5(RAG_NAMESPACE, f"https://exam-tutor.local/rag/{slug}")


# ---------------------------------------------------------------------------
# Загрузка и валидация
# ---------------------------------------------------------------------------
def _load_json(path: Path, *, required: bool = True) -> Any:
    if not path.exists():
        if required:
            raise FileNotFoundError(f"Не найден файл контента: {path}")
        return None
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def _require_str(obj: dict[str, Any], key: str, *, where: str, allow_empty: bool = False) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ContentValidationError(f"{where}: поле '{key}' должно быть непустой строкой.")
    return value


def _require_int(obj: dict[str, Any], key: str, *, where: str) -> int:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContentValidationError(f"{where}: поле '{key}' должно быть целым числом.")
    return value


def validate_topics(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise ContentValidationError("topics.json: ожидается непустой массив тем.")
    seen: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        where = f"topics[{index}]"
        if not isinstance(item, dict):
            raise ContentValidationError(f"{where}: ожидается объект.")
        code = _require_str(item, "code", where=where)
        if not TOPIC_CODE_RE.match(code):
            raise ContentValidationError(f"{where}: некорректный code '{code}'.")
        if code in seen:
            raise ContentValidationError(f"topics.json: дублирующийся code '{code}'.")
        seen.add(code)
        exam_type = _require_str(item, "exam_type", where=where)
        if exam_type not in {"oge", "ege"}:
            raise ContentValidationError(f"{where}: exam_type должен быть oge или ege.")
        subject_code = _require_str(item, "subject_code", where=where)
        if subject_code != "math":
            raise ContentValidationError(f"{where}: поддерживается только subject_code='math'.")
        title = _require_str(item, "title", where=where)
        description = item.get("description") or ""
        if not isinstance(description, str):
            raise ContentValidationError(f"{where}: description должен быть строкой.")
        order_index = _require_int(item, "order_index", where=where)
        if order_index < 0:
            raise ContentValidationError(f"{where}: order_index не может быть отрицательным.")
        cleaned.append(
            {
                "code": code,
                "exam_type": exam_type,
                "subject_code": subject_code,
                "title": title.strip(),
                "description": description.strip(),
                "order_index": order_index,
            }
        )
    return cleaned


def _validate_criteria(criteria: Any, *, where: str) -> dict[str, Any] | None:
    if criteria is None:
        return None
    if not isinstance(criteria, dict):
        raise ContentValidationError(f"{where}: criteria должен быть объектом или null.")
    max_score = criteria.get("max_score")
    if isinstance(max_score, bool) or not isinstance(max_score, (int, float)):
        raise ContentValidationError(f"{where}: criteria.max_score должен быть числом.")
    levels = criteria.get("levels")
    if not isinstance(levels, list) or not levels:
        raise ContentValidationError(f"{where}: criteria.levels должен быть непустым массивом.")
    for level_index, level in enumerate(levels):
        if not isinstance(level, dict):
            raise ContentValidationError(f"{where}: criteria.levels[{level_index}] должен быть объектом.")
        score = level.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise ContentValidationError(f"{where}: criteria.levels[{level_index}].score должен быть числом.")
        if not isinstance(level.get("text"), str) or not level["text"].strip():
            raise ContentValidationError(f"{where}: criteria.levels[{level_index}].text должен быть строкой.")
    return {"max_score": float(max_score), "levels": [dict(level) for level in levels]}


def _validate_source(source: Any, *, where: str) -> dict[str, Any]:
    if not isinstance(source, dict):
        raise ContentValidationError(f"{where}: source должен быть объектом.")
    kind = _require_str(source, "kind", where=f"{where}.source")
    if kind not in SOURCE_KINDS:
        raise ContentValidationError(f"{where}: недопустимый source.kind '{kind}'.")
    label = _require_str(source, "label", where=f"{where}.source")
    url = source.get("url")
    if url is not None:
        if not isinstance(url, str) or not url.strip():
            raise ContentValidationError(f"{where}: source.url должен быть строкой или null.")
        if kind == "official_fipi":
            if not url.startswith(OFFICIAL_URL_PREFIXES):
                raise ContentValidationError(
                    f"{where}: official_fipi source.url должен указывать на официальный домен ФИПИ."
                )
        else:
            raise ContentValidationError(f"{where}: только official_fipi может иметь непустой source.url.")
    publisher = source.get("publisher")
    if publisher is not None and not isinstance(publisher, str):
        raise ContentValidationError(f"{where}: source.publisher должен быть строкой.")
    publication_year = source.get("publication_year")
    if publication_year is not None and (
        isinstance(publication_year, bool) or not isinstance(publication_year, int)
    ):
        raise ContentValidationError(f"{where}: source.publication_year должен быть целым числом.")
    document_version = source.get("document_version")
    if document_version is not None and not isinstance(document_version, str):
        raise ContentValidationError(f"{where}: source.document_version должен быть строкой.")
    return {
        "kind": kind,
        "label": label.strip(),
        "url": url.strip() if isinstance(url, str) else None,
        "publisher": publisher.strip() if isinstance(publisher, str) else None,
        "publication_year": publication_year,
        "document_version": document_version.strip() if isinstance(document_version, str) else None,
    }


def validate_tasks(raw: Any, topic_codes: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise ContentValidationError("tasks.json: ожидается непустой массив заданий.")
    seen_slugs: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        where = f"tasks[{index}]"
        if not isinstance(item, dict):
            raise ContentValidationError(f"{where}: ожидается объект.")
        slug = _require_str(item, "slug", where=where)
        if not SLUG_RE.match(slug):
            raise ContentValidationError(f"{where}: некорректный slug '{slug}'.")
        if slug in seen_slugs:
            raise ContentValidationError(f"tasks.json: дублирующийся slug '{slug}'.")
        seen_slugs.add(slug)
        where = f"tasks[{slug}]"

        exam_type = _require_str(item, "exam_type", where=where)
        if exam_type not in {"oge", "ege"}:
            raise ContentValidationError(f"{where}: exam_type должен быть oge или ege.")
        subject_code = _require_str(item, "subject_code", where=where)
        if subject_code != "math":
            raise ContentValidationError(f"{where}: поддерживается только subject_code='math'.")
        topic_code = _require_str(item, "topic_code", where=where)
        topic = topic_codes.get(topic_code)
        if topic is None:
            raise ContentValidationError(f"{where}: topic_code '{topic_code}' отсутствует в topics.json.")
        if topic["exam_type"] != exam_type:
            raise ContentValidationError(
                f"{where}: тема '{topic_code}' относится к exam_type='{topic['exam_type']}', а задание — '{exam_type}'."
            )
        if topic["subject_code"] != subject_code:
            raise ContentValidationError(f"{where}: subject_code не совпадает с темой.")

        exam_number = _require_int(item, "exam_number", where=where)
        max_number = 25 if exam_type == "oge" else 19
        if not 1 <= exam_number <= max_number:
            raise ContentValidationError(f"{where}: exam_number должен быть от 1 до {max_number}.")
        difficulty = _require_int(item, "difficulty", where=where)
        if not 1 <= difficulty <= 5:
            raise ContentValidationError(f"{where}: difficulty должен быть от 1 до 5.")

        task_type = _require_str(item, "task_type", where=where)
        if task_type not in TASK_TYPES:
            raise ContentValidationError(f"{where}: недопустимый task_type '{task_type}'.")
        answer_format = _require_str(item, "answer_format", where=where)
        if answer_format not in ANSWER_FORMATS:
            raise ContentValidationError(f"{where}: недопустимый answer_format '{answer_format}'.")
        statement = _require_str(item, "statement", where=where)
        correct_answer = _require_str(item, "correct_answer", where=where)
        solution = _require_str(item, "solution", where=where)
        concept_explanation = _require_str(item, "concept_explanation", where=where)

        choices = item.get("choices")
        if task_type == "single_choice":
            if answer_format != "choice":
                raise ContentValidationError(f"{where}: single_choice требует answer_format='choice'.")
            if not isinstance(choices, list) or not 2 <= len(choices) <= 6:
                raise ContentValidationError(f"{where}: для single_choice нужно 2–6 вариантов choices.")
            keys: set[str] = set()
            for choice_index, choice in enumerate(choices):
                if not isinstance(choice, dict) or not isinstance(choice.get("key"), str):
                    raise ContentValidationError(f"{where}: choices[{choice_index}] должен содержать строковый key.")
                if not isinstance(choice.get("text"), str) or not choice["text"].strip():
                    raise ContentValidationError(f"{where}: choices[{choice_index}].text должен быть строкой.")
                if choice["key"] in keys:
                    raise ContentValidationError(f"{where}: дублирующийся key варианта '{choice['key']}'.")
                keys.add(choice["key"])
            if correct_answer not in keys:
                raise ContentValidationError(f"{where}: correct_answer должен совпадать с key одного из choices.")
        else:
            if choices is not None:
                raise ContentValidationError(f"{where}: choices допустимы только для single_choice.")
            if answer_format == "choice":
                raise ContentValidationError(f"{where}: answer_format='choice' допустим только для single_choice.")
            if task_type == "short_answer" and answer_format == "text" and not correct_answer.strip():
                raise ContentValidationError(f"{where}: пустой correct_answer.")

        tolerance = item.get("tolerance")
        if tolerance is not None:
            if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or tolerance < 0:
                raise ContentValidationError(f"{where}: tolerance должен быть числом >= 0 или null.")
        if answer_format == "decimal" and tolerance is None:
            tolerance = 0.01
        if answer_format != "decimal":
            tolerance = None

        unit = item.get("unit")
        if unit is not None and (not isinstance(unit, str) or not unit.strip()):
            raise ContentValidationError(f"{where}: unit должен быть строкой или null.")

        hint_ladder = item.get("hint_ladder")
        if not isinstance(hint_ladder, list) or not 3 <= len(hint_ladder) <= 4:
            raise ContentValidationError(f"{where}: hint_ladder должен содержать 3–4 подсказки.")
        if any(not isinstance(hint, str) or not hint.strip() for hint in hint_ladder):
            raise ContentValidationError(f"{where}: каждая подсказка hint_ladder должна быть непустой строкой.")

        criteria = _validate_criteria(item.get("criteria"), where=where)
        source = _validate_source(item.get("source"), where=where)

        cleaned.append(
            {
                "slug": slug,
                "exam_type": exam_type,
                "subject_code": subject_code,
                "topic_code": topic_code,
                "exam_number": exam_number,
                "difficulty": difficulty,
                "task_type": task_type,
                "answer_format": answer_format,
                "statement": statement.strip(),
                "choices": choices,
                "correct_answer": correct_answer.strip(),
                "tolerance": tolerance,
                "unit": unit.strip() if isinstance(unit, str) else None,
                "hint_ladder": [hint.strip() for hint in hint_ladder],
                "concept_explanation": concept_explanation.strip(),
                "solution": solution.strip(),
                "criteria": criteria,
                "source": source,
                "has_formula": "$" in statement,
            }
        )
    return cleaned


def _validate_rag_documents(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise ContentValidationError("rag_documents.json: ожидается непустой массив документов.")
    seen: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        where = f"rag_documents[{index}]"
        if not isinstance(item, dict):
            raise ContentValidationError(f"{where}: ожидается объект.")
        slug = _require_str(item, "slug", where=where)
        if slug in seen:
            raise ContentValidationError(f"rag_documents.json: дублирующийся slug '{slug}'.")
        seen.add(slug)
        exam_type = _require_str(item, "exam_type", where=where)
        if exam_type not in {"oge", "ege"}:
            raise ContentValidationError(f"{where}: exam_type должен быть oge или ege.")
        document_kind = _require_str(item, "document_kind", where=where)
        if document_kind not in DOCUMENT_KINDS:
            raise ContentValidationError(f"{where}: недопустимый document_kind '{document_kind}'.")
        source_url = _require_str(item, "source_url", where=where)
        if not source_url.startswith(OFFICIAL_URL_PREFIXES):
            raise ContentValidationError(f"{where}: source_url должен указывать на официальный домен ФИПИ.")
        publication_year = item.get("publication_year")
        if publication_year is not None and (
            isinstance(publication_year, bool) or not isinstance(publication_year, int)
        ):
            raise ContentValidationError(f"{where}: publication_year должен быть целым числом.")
        sha256 = item.get("sha256")
        if sha256 is not None and (not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha256)):
            raise ContentValidationError(f"{where}: sha256 должен быть hex-строкой из 64 символов.")
        cleaned.append(
            {
                "slug": slug,
                "document_title": _require_str(item, "document_title", where=where).strip(),
                "source": _require_str(item, "source", where=where).strip(),
                "source_url": source_url.strip(),
                "document_version": _require_str(item, "document_version", where=where).strip(),
                "publication_year": publication_year,
                "exam_type": exam_type,
                "subject_code": _require_str(item, "subject_code", where=where).strip(),
                "document_kind": document_kind,
                "license_note": item.get("license_note"),
                "file_name": item.get("file_name"),
                "sha256": sha256,
            }
        )
    return cleaned


def _load_rag_chunks(path: Path, document_slugs: set[str]) -> dict[str, list[dict[str, Any]]]:
    if not path.exists():
        return {}
    grouped: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, int]] = set()
    with path.open("r", encoding="utf-8-sig") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                item = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ContentValidationError(f"rag_chunks.jsonl:{line_number}: некорректный JSON ({exc}).")
            if not isinstance(item, dict):
                raise ContentValidationError(f"rag_chunks.jsonl:{line_number}: ожидается объект.")
            document_slug = item.get("document_slug")
            if document_slug not in document_slugs:
                raise ContentValidationError(
                    f"rag_chunks.jsonl:{line_number}: неизвестный document_slug '{document_slug}'."
                )
            chunk_index = item.get("chunk_index")
            if isinstance(chunk_index, bool) or not isinstance(chunk_index, int) or chunk_index < 0:
                raise ContentValidationError(f"rag_chunks.jsonl:{line_number}: chunk_index должен быть целым >= 0.")
            text = item.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ContentValidationError(f"rag_chunks.jsonl:{line_number}: text должен быть непустой строкой.")
            key = (str(document_slug), chunk_index)
            if key in seen:
                raise ContentValidationError(
                    f"rag_chunks.jsonl:{line_number}: дублирующийся chunk_index {chunk_index} у '{document_slug}'."
                )
            seen.add(key)
            topic = item.get("topic")
            if topic is not None and not isinstance(topic, str):
                raise ContentValidationError(f"rag_chunks.jsonl:{line_number}: topic должен быть строкой или null.")
            task_number = item.get("task_number")
            if task_number is not None and (
                isinstance(task_number, bool) or not isinstance(task_number, int)
            ):
                raise ContentValidationError(
                    f"rag_chunks.jsonl:{line_number}: task_number должен быть целым или null."
                )
            grouped.setdefault(str(document_slug), []).append(
                {
                    "chunk_index": chunk_index,
                    "text": text.strip(),
                    "topic": topic.strip() if isinstance(topic, str) else None,
                    "task_number": task_number,
                }
            )
    return grouped


# ---------------------------------------------------------------------------
# Сид
# ---------------------------------------------------------------------------
async def _seed_catalog(db: AsyncSession, report: SeedReport) -> dict[str, dict[str, Any]]:
    """Заполнить справочники и вернуть карту тем по code."""
    # Subjects
    subject_by_code: dict[str, Subject] = {}
    for spec in SUBJECTS:
        subject = await db.scalar(select(Subject).where(Subject.code == spec["code"]))
        if subject is None:
            subject = Subject(code=spec["code"], name=spec["name"], description=spec["description"])
            db.add(subject)
            await db.flush()
        else:
            subject.name = spec["name"]
            subject.description = spec["description"]
        subject_by_code[spec["code"]] = subject
    report.subjects += len(subject_by_code)

    # Exams
    for spec in EXAMS:
        subject = subject_by_code["math"]
        exam = await db.scalar(select(Exam).where(Exam.code == spec["code"]))
        if exam is None:
            exam = Exam(
                subject_id=subject.id,
                code=spec["code"],
                exam_type=spec["exam_type"],
                title=spec["title"],
                max_primary_score=spec["max_primary_score"],
                duration_minutes=spec["duration_minutes"],
            )
            db.add(exam)
        else:
            exam.subject_id = subject.id
            exam.exam_type = spec["exam_type"]
            exam.title = spec["title"]
            exam.max_primary_score = spec["max_primary_score"]
            exam.duration_minutes = spec["duration_minutes"]
        await db.flush()
        report.exams += 1

    return subject_by_code


async def _seed_topics_and_tasks(
    db: AsyncSession, content_dir: Path, report: SeedReport
) -> None:
    raw_topics = _load_json(content_dir / "topics.json")
    topics = validate_topics(raw_topics)
    topic_codes = {topic["code"]: topic for topic in topics}

    topic_models: dict[str, Topic] = {}
    for spec in topics:
        topic = await db.scalar(select(Topic).where(Topic.code == spec["code"]))
        if topic is None:
            topic = Topic(
                code=spec["code"],
                exam_type=spec["exam_type"],
                subject_code=spec["subject_code"],
                title=spec["title"],
                description=spec["description"],
                order_index=spec["order_index"],
            )
            db.add(topic)
        else:
            topic.exam_type = spec["exam_type"]
            topic.subject_code = spec["subject_code"]
            topic.title = spec["title"]
            topic.description = spec["description"]
            topic.order_index = spec["order_index"]
        await db.flush()
        topic_models[spec["code"]] = topic
        report.topics += 1

    raw_tasks = _load_json(content_dir / "tasks.json")
    tasks = validate_tasks(raw_tasks, topic_codes)
    for spec in tasks:
        tid = task_uuid(spec["slug"])
        task = await db.get(Task, tid)
        topic = topic_models[spec["topic_code"]]
        if task is None:
            task = Task(id=tid, slug=spec["slug"])
            db.add(task)
        task.exam_type = spec["exam_type"]
        task.subject_code = spec["subject_code"]
        task.topic_id = topic.id
        task.exam_number = spec["exam_number"]
        task.difficulty = spec["difficulty"]
        task.task_type = spec["task_type"]
        task.answer_format = spec["answer_format"]
        task.statement = spec["statement"]
        task.choices = spec["choices"]
        task.unit = spec["unit"]
        task.has_formula = spec["has_formula"]
        task.is_verified = True
        await db.flush()

        answer = await db.get(TaskAnswer, tid)
        if answer is None:
            answer = TaskAnswer(task_id=tid, correct_answer=spec["correct_answer"])
            db.add(answer)
        answer.correct_answer = spec["correct_answer"]
        answer.tolerance = spec["tolerance"]
        answer.solution = spec["solution"]
        answer.concept_explanation = spec["concept_explanation"]
        answer.hint_ladder = spec["hint_ladder"]
        answer.criteria = spec["criteria"]
        report.task_answers += 1

        source = await db.scalar(select(TaskSource).where(TaskSource.task_id == tid))
        if source is None:
            source = TaskSource(task_id=tid, kind=spec["source"]["kind"], label=spec["source"]["label"])
            db.add(source)
        source.kind = spec["source"]["kind"]
        source.label = spec["source"]["label"]
        source.url = spec["source"]["url"]
        source.publisher = spec["source"]["publisher"]
        source.publication_year = spec["source"]["publication_year"]
        source.document_version = spec["source"]["document_version"]
        report.task_sources += 1
        report.tasks += 1
        await db.flush()


async def _seed_rag(db: AsyncSession, content_dir: Path, report: SeedReport) -> None:
    docs_path = content_dir / "rag_documents.json"
    raw_docs = _load_json(docs_path, required=False)
    if raw_docs is None:
        report.skipped_rag = True
        report.warnings.append("rag_documents.json не найден — RAG-метаданные пропущены.")
        return
    docs = _validate_rag_documents(raw_docs)
    chunks_by_slug = _load_rag_chunks(content_dir / "rag_chunks.jsonl", {doc["slug"] for doc in docs})

    for spec in docs:
        doc_id = rag_document_uuid(spec["slug"])
        document = await db.get(RagDocument, doc_id)
        if document is None:
            document = RagDocument(id=doc_id, slug=spec["slug"])
            db.add(document)
        document.document_title = spec["document_title"]
        document.source = spec["source"]
        document.source_url = spec["source_url"]
        document.document_version = spec["document_version"]
        document.publication_year = spec["publication_year"]
        document.exam_type = spec["exam_type"]
        document.subject_code = spec["subject_code"]
        document.document_kind = spec["document_kind"]
        document.license_note = spec["license_note"]
        document.file_name = spec["file_name"]
        document.sha256 = spec["sha256"]
        await db.flush()
        report.rag_documents += 1

        desired = chunks_by_slug.get(spec["slug"], [])
        existing = (
            await db.scalars(select(RagChunk).where(RagChunk.document_id == document.id))
        ).all()
        by_index = {chunk.chunk_index: chunk for chunk in existing}
        desired_indexes = {chunk["chunk_index"] for chunk in desired}
        for stale_index, chunk in by_index.items():
            if stale_index not in desired_indexes:
                await db.delete(chunk)
        for chunk_spec in sorted(desired, key=lambda item: item["chunk_index"]):
            chunk = by_index.get(chunk_spec["chunk_index"])
            if chunk is None:
                chunk = RagChunk(
                    document_id=document.id, chunk_index=chunk_spec["chunk_index"], text=chunk_spec["text"]
                )
                db.add(chunk)
            chunk.text = chunk_spec["text"]
            chunk.topic = chunk_spec["topic"]
            chunk.task_number = chunk_spec["task_number"]
            chunk.content_hash = hashlib.sha256(chunk_spec["text"].encode("utf-8")).hexdigest()
            report.rag_chunks += 1
        await db.flush()


async def _seed_optional_extensions(db: AsyncSession, report: SeedReport) -> None:
    """Вызвать доступные сидеры Extension v2 (billing/skills/verification/admin).

    Импорт и выполнение каждого хука изолированы: отсутствующий модуль —
    это нормально (warning), а ошибка сидера откатывается до savepoint,
    попадает в warning/лог и не мешает основному сиду контента.
    """
    for module_name, function_names in OPTIONAL_EXTENSION_SEEDERS:
        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            report.warnings.append(f"{module_name}: сидер недоступен ({exc}).")
            continue
        seed_function = next(
            (
                candidate
                for name in function_names
                if callable(candidate := getattr(module, name, None))
            ),
            None,
        )
        if seed_function is None:
            report.warnings.append(
                f"{module_name}: не найдена функция сидера ({', '.join(function_names)})."
            )
            continue
        try:
            async with db.begin_nested():
                result = seed_function(db)
                if inspect.isawaitable(result):
                    result = await result
            report.extensions[module_name] = result if result is not None else "ok"
        except Exception as exc:  # noqa: BLE001 - необязательный хук не должен ронять seed_all
            logger.warning(
                "optional_seed_failed",
                extra={"event": "optional_seed_failed", "seeder": module_name, "error": type(exc).__name__},
            )
            report.warnings.append(f"{module_name}: ошибка сидера ({type(exc).__name__}: {exc}).")


async def seed_all(
    db: AsyncSession,
    content_dir: str | Path | None = None,
    *,
    include_rag: bool = True,
    include_extensions: bool = True,
    commit: bool = True,
) -> SeedReport:
    """Идемпотентно загрузить контент и доступные Extension v2-сидеры.

    ``include_extensions=False`` позволяет засеять только базовый контент.
    Возвращает счётчики и предупреждения (``report.warnings``).
    """
    directory = Path(content_dir) if content_dir is not None else get_settings().content_path()
    report = SeedReport()
    await _seed_catalog(db, report)
    await _seed_topics_and_tasks(db, directory, report)
    if include_rag:
        await _seed_rag(db, directory, report)
    else:
        report.skipped_rag = True
    if include_extensions:
        await _seed_optional_extensions(db, report)
    if commit:
        await db.commit()
    else:
        await db.flush()
    return report


def default_content_dir() -> Path:
    configured = get_settings().content_dir
    path = Path(configured)
    if not path.is_absolute():
        path = BACKEND_DIR / path
    return path


__all__ = [
    "ContentValidationError",
    "SeedReport",
    "default_content_dir",
    "rag_document_uuid",
    "seed_all",
    "task_uuid",
    "validate_tasks",
    "validate_topics",
]
