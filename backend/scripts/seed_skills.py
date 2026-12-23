"""Идемпотентный seed графа навыков: ``python -m scripts.seed_skills`` (cwd=backend/).

Источник — ``backend/content/skill_graph.json`` (+ ``topics.json``/``tasks.json``
для валидации и разрешения slug→task). Скрипт:
* upsert-ит домены и навыки (``skill_nodes``) по ``code``;
* upsert-ит зависимости (``skill_dependencies``) и удаляет устаревшие рёбра
  управляемых навыков;
* upsert-ит связи заданий (``task_skill_links``), пропуская slug, которого ещё
  нет в БД (например, ``oge-quadratic-roots`` до добавления задания);
* создаёт недостающие калибровки (``question_calibrations``) с начальным
  ``difficulty_b = (difficulty - 3) * 0.8``, НЕ сбрасывая накопленные
  ``attempts_count``/``correct_count``/``difficulty_b`` существующих строк;
* НЕ удаляет пользовательские данные (skill_mastery/history и т.п.) и НЕ
  удаляет узлы, пропавшие из контента (только не обновляет их).

``seed_skills(db)`` не коммитит (вызывает flush) — его можно вызывать из
``seed_all`` в общей транзакции. Standalone ``main()`` открывает сессию и
коммитит. Повторный запуск идемпотентен: created-счётчики = 0, total те же.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Позволяет запускать как `python scripts/seed_skills.py` и `python -m scripts.seed_skills`.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.models import (  # noqa: E402
    QuestionCalibration,
    SkillDependency,
    SkillNode,
    Task,
    TaskSkillLink,
    Topic,
)
from app.services.diagnostic.skill_graph import (  # noqa: E402
    CALIBRATION_VERSION,
    DEFAULT_SUBJECT,
    DOMAIN_KIND,
    SKILL_KIND,
    load_content_files,
    normalize_criteria,
    validate_skill_graph_content,
)


@dataclass
class SkillSeedReport:
    """Итоги seed (для печати и тестов)."""

    domains_total: int = 0
    domains_created: int = 0
    skills_total: int = 0
    skills_created: int = 0
    dependencies_total: int = 0
    dependencies_created: int = 0
    dependencies_removed: int = 0
    task_links_total: int = 0
    task_links_created: int = 0
    task_links_removed: int = 0
    calibrations_total: int = 0
    calibrations_created: int = 0
    tasks_resolved: int = 0
    tasks_missing: int = 0
    missing_task_slugs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            "Seed навыков завершён: "
            f"domains={self.domains_total} (создано {self.domains_created}), "
            f"skills={self.skills_total} (создано {self.skills_created}), "
            f"dependencies={self.dependencies_total} (создано {self.dependencies_created}, "
            f"удалено устаревших {self.dependencies_removed}), "
            f"task_links={self.task_links_total} (создано {self.task_links_created}, "
            f"удалено устаревших {self.task_links_removed}), "
            f"calibrations={self.calibrations_total} (создано {self.calibrations_created}), "
            f"tasks_resolved={self.tasks_resolved}, tasks_missing={self.tasks_missing}"
        )


async def seed_skills(
    db: AsyncSession,
    content_dir: str | Path | None = None,
) -> SkillSeedReport:
    """Идемпотентно загрузить граф навыков из контента. Не коммитит."""
    if content_dir is None:
        try:
            from app.core.config import get_settings

            content_dir = get_settings().content_path()
        except Exception:  # pragma: no cover - fallback на backend/content
            content_dir = None
    report = SkillSeedReport()
    validation = validate_skill_graph_content(content_dir)
    report.warnings.extend(validation.warnings)
    if validation.errors:
        raise ValueError(
            "Некорректный skill_graph.json: " + "; ".join(validation.errors[:20])
        )

    raw, tasks_raw, _topics_raw, _base = load_content_files(content_dir)
    subject_code = str(raw.get("subject_code") or DEFAULT_SUBJECT)

    topics = (await db.scalars(select(Topic).where(Topic.subject_code == subject_code))).all()
    topic_by_code: dict[str, Topic] = {topic.code: topic for topic in topics}
    if not topics:
        raise RuntimeError(
            "В БД нет тем для seed навыков. Сначала выполните seed контента "
            "(python -m scripts.seed_content), затем повторите seed_skills."
        )
    tasks = (await db.scalars(select(Task).where(Task.subject_code == subject_code))).all()
    task_by_slug: dict[str, Task] = {task.slug: task for task in tasks}

    # ------------------------------------------------------------------
    # 1) Домены
    # ------------------------------------------------------------------
    domain_nodes: dict[str, SkillNode] = {}
    domain_ids_by_code: dict[str, int] = {}
    for position, item in enumerate(raw.get("domains") or [], start=1):
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        node = await db.scalar(select(SkillNode).where(SkillNode.code == code))
        created = node is None
        if node is None:
            node = SkillNode(code=code)
            db.add(node)
        node.subject_code = subject_code
        node.exam_type = None
        node.parent_id = None
        node.topic_id = None
        node.title = str(item.get("title") or code)
        node.description = str(item.get("description") or "")
        node.difficulty = int(item.get("difficulty") or 1)
        node.kind = DOMAIN_KIND
        node.mastery_criteria = None
        node.order_index = int(item.get("order_index") or position)
        node.is_active = bool(item.get("is_active", True))
        await db.flush()
        domain_nodes[code] = node
        domain_ids_by_code[code] = int(node.id)
        report.domains_total += 1
        if created:
            report.domains_created += 1

    # ------------------------------------------------------------------
    # 2) Навыки
    # ------------------------------------------------------------------
    skill_nodes: dict[str, SkillNode] = {}
    skipped_skills: set[str] = set()
    for item in raw.get("skills") or []:
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        topic_code = str(item.get("topic_code") or "")
        topic = topic_by_code.get(topic_code)
        if topic is None:
            report.warnings.append(
                f"навык {code}: тема {topic_code!r} не найдена в БД — навык пропущен"
            )
            skipped_skills.add(code)
            continue
        node = await db.scalar(select(SkillNode).where(SkillNode.code == code))
        created = node is None
        if node is None:
            node = SkillNode(code=code)
            db.add(node)
        domain_code = item.get("domain_code")
        node.subject_code = subject_code
        node.exam_type = str(item.get("exam_type") or item.get("exam_scope") or "").lower() or None
        node.parent_id = domain_ids_by_code.get(str(domain_code)) if domain_code else None
        node.topic_id = int(topic.id)
        node.title = str(item.get("title") or code)
        node.description = str(item.get("description") or "")
        node.difficulty = max(1, min(5, int(item.get("difficulty") or 2)))
        node.kind = SKILL_KIND
        node.mastery_criteria = normalize_criteria(item.get("mastery_criteria"))
        node.order_index = int(item.get("order_index") or 0)
        node.is_active = bool(item.get("is_active", True))
        await db.flush()
        skill_nodes[code] = node
        report.skills_total += 1
        if created:
            report.skills_created += 1
    if skipped_skills:
        report.warnings.append(
            "пропущены навыки без темы в БД: " + ", ".join(sorted(skipped_skills))
        )

    # ------------------------------------------------------------------
    # 3) Зависимости (upsert + удаление устаревших рёбер управляемых навыков)
    # ------------------------------------------------------------------
    desired_deps: dict[tuple[int, int], str] = {}
    for dep in raw.get("dependencies") or []:
        skill_code = str(dep.get("skill_code") or "")
        prereq_code = str(dep.get("prerequisite_code") or "")
        skill = skill_nodes.get(skill_code)
        prereq = skill_nodes.get(prereq_code)
        if skill is None or prereq is None:
            continue
        strength = str(dep.get("strength") or "required")
        if strength not in ("required", "recommended"):
            strength = "required"
        desired_deps[(int(skill.id), int(prereq.id))] = strength

    managed_skill_ids = [int(node.id) for node in skill_nodes.values()]
    existing_deps: list[SkillDependency] = []
    if managed_skill_ids:
        existing_deps = list(
            (
                await db.scalars(
                    select(SkillDependency).where(
                        SkillDependency.skill_id.in_(managed_skill_ids)
                    )
                )
            ).all()
        )
    existing_dep_by_pair = {(int(row.skill_id), int(row.prerequisite_id)): row for row in existing_deps}
    for (skill_id, prereq_id), strength in desired_deps.items():
        row = existing_dep_by_pair.get((skill_id, prereq_id))
        if row is None:
            db.add(
                SkillDependency(
                    skill_id=skill_id, prerequisite_id=prereq_id, strength=strength
                )
            )
            report.dependencies_created += 1
        elif row.strength != strength:
            row.strength = strength
    for pair, row in existing_dep_by_pair.items():
        if pair not in desired_deps:
            await db.delete(row)
            report.dependencies_removed += 1
    await db.flush()
    report.dependencies_total = len(desired_deps)

    # ------------------------------------------------------------------
    # 4) Связи заданий (slug → task; отсутствующий slug пропускаем)
    # ------------------------------------------------------------------
    links_raw = raw.get("task_skill_links") or {}
    desired_links: dict[uuid.UUID, dict[int, tuple[float, bool]]] = {}
    missing_slugs: list[str] = []
    for slug, entries in links_raw.items():
        task = task_by_slug.get(str(slug))
        if task is None:
            missing_slugs.append(str(slug))
            continue
        wanted: dict[int, tuple[float, bool]] = {}
        for entry in entries or []:
            skill_code = str(entry.get("skill_code") or entry.get("code") or "")
            skill = skill_nodes.get(skill_code)
            if skill is None:
                continue
            try:
                weight = float(entry.get("weight", 1.0))
            except (TypeError, ValueError):
                weight = 1.0
            if weight <= 0:
                continue
            wanted[int(skill.id)] = (weight, bool(entry.get("is_primary", True)))
        if wanted:
            desired_links[task.id] = wanted
    report.missing_task_slugs = sorted(set(missing_slugs))
    report.tasks_missing = len(report.missing_task_slugs)
    for slug in report.missing_task_slugs:
        report.warnings.append(
            f"задание {slug!r} ещё отсутствует в БД — связи/калибровка будут созданы "
            "при повторном запуске seed_skills после добавления задания"
        )
    report.tasks_resolved = len(desired_links)

    managed_task_ids = list(desired_links.keys())
    existing_links: list[TaskSkillLink] = []
    if managed_task_ids:
        existing_links = list(
            (
                await db.scalars(
                    select(TaskSkillLink).where(TaskSkillLink.task_id.in_(managed_task_ids))
                )
            ).all()
        )
    existing_link_by_pair = {(row.task_id, int(row.skill_id)): row for row in existing_links}
    for task_id, wanted in desired_links.items():
        for skill_id, (weight, is_primary) in wanted.items():
            row = existing_link_by_pair.get((task_id, skill_id))
            if row is None:
                db.add(
                    TaskSkillLink(
                        task_id=task_id,
                        skill_id=skill_id,
                        weight=weight,
                        is_primary=is_primary,
                    )
                )
                report.task_links_created += 1
            else:
                if abs(float(row.weight or 0.0) - weight) > 1e-9:
                    row.weight = weight
                if bool(row.is_primary) != is_primary:
                    row.is_primary = is_primary
    for (task_id, skill_id), row in existing_link_by_pair.items():
        if skill_id not in desired_links.get(task_id, {}):
            await db.delete(row)
            report.task_links_removed += 1
    await db.flush()
    report.task_links_total = sum(len(v) for v in desired_links.values())

    # ------------------------------------------------------------------
    # 5) Калибровки: только недостающие (накопленные значения не сбрасываем)
    # ------------------------------------------------------------------
    resolved_task_ids = list(desired_links.keys())
    existing_cals: list[QuestionCalibration] = []
    if resolved_task_ids:
        existing_cals = list(
            (
                await db.scalars(
                    select(QuestionCalibration).where(
                        QuestionCalibration.task_id.in_(resolved_task_ids)
                    )
                )
            ).all()
        )
    existing_cal_ids = {row.task_id for row in existing_cals}
    report.calibrations_total = len(existing_cal_ids)
    for task_id in resolved_task_ids:
        if task_id in existing_cal_ids:
            continue
        task = next((t for t in tasks if t.id == task_id), None)
        if task is None:  # pragma: no cover - defensive
            continue
        db.add(
            QuestionCalibration(
                task_id=task_id,
                difficulty_b=round((float(task.difficulty) - 3.0) * 0.8, 4),
                discrimination_a=1.0,
                guessing_c=0.0,
                attempts_count=0,
                correct_count=0,
                avg_time_ms=None,
                calibration_version=CALIBRATION_VERSION,
            )
        )
        report.calibrations_created += 1
        report.calibrations_total += 1
    await db.flush()
    report.warnings.extend(validation.warnings)

    # Дедупликация предупреждений (валидация + seed).
    seen: set[str] = set()
    unique_warnings: list[str] = []
    for warning in report.warnings:
        if warning not in seen:
            seen.add(warning)
            unique_warnings.append(warning)
    report.warnings = unique_warnings
    return report


async def run(content_dir: str | None = None) -> int:
    """Standalone-запуск: своя сессия, commit, печать счётчиков."""
    from app.db.session import async_session_factory, dispose_engine

    try:
        async with async_session_factory() as session:
            try:
                report = await seed_skills(session, content_dir)
                await session.commit()
            except (ValueError, RuntimeError, FileNotFoundError) as exc:
                await session.rollback()
                print(f"Ошибка seed навыков: {exc}", file=sys.stderr)
                return 2
        print(report.summary())
        for warning in report.warnings:
            print(f"WARNING: {warning}", file=sys.stderr)
        return 0
    finally:
        await dispose_engine()


def main() -> int:
    parser = argparse.ArgumentParser(description="Идемпотентный seed графа навыков ExamTutor.")
    parser.add_argument(
        "--content-dir",
        default=None,
        help="Каталог контента (по умолчанию backend/content).",
    )
    args = parser.parse_args()
    return asyncio.run(run(args.content_dir))


if __name__ == "__main__":
    raise SystemExit(main())
