"""Граф навыков (skill graph): загрузка, кэш и чистые алгоритмы.

Источник данных в БД: ``skill_nodes`` + ``skill_dependencies`` +
``task_skill_links`` (+ ``topics``). Тот же граф можно загрузить из
``backend/content/skill_graph.json`` без БД — это используется seed-скриптом,
валидацией контента и unit-тестами.

Граф неизменяем: после загрузки это обычные dataclass-снимки без ORM-связей,
поэтому его безопасно кэшировать в процессе и переиспользовать между
запросами. После изменения графа в БД вызовите ``invalidate_skill_graph_cache()``
или передайте ``refresh=True``.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

DEFAULT_MASTERY_CRITERIA: dict[str, Any] = {
    "strong": 0.75,
    "weak": 0.45,
    "min_attempts": 2,
}
DOMAIN_KIND = "domain"
SKILL_KIND = "skill"
EXAM_TYPES = ("oge", "ege")
DEPENDENCY_STRENGTHS = ("required", "recommended")
CALIBRATION_VERSION = "elo-v1"
DEFAULT_SUBJECT = "math"
DEFAULT_CONTENT_DIR = Path(__file__).resolve().parents[3] / "content"


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if result != result or result in (float("inf"), float("-inf")):
        return default
    return result


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def normalize_criteria(raw: Any) -> dict[str, Any]:
    """Вернуть mastery_criteria с дефолтами (strong/weak/min_attempts)."""
    base = dict(DEFAULT_MASTERY_CRITERIA)
    if isinstance(raw, Mapping):
        for key in ("strong", "weak", "min_attempts"):
            if key in raw and raw[key] is not None:
                base[key] = raw[key]
    strong = min(0.99, max(0.5, _as_float(base.get("strong"), 0.75)))
    weak = min(0.9, max(0.05, _as_float(base.get("weak"), 0.45)))
    if weak >= strong:
        weak = max(0.05, strong - 0.2)
    base["strong"] = strong
    base["weak"] = weak
    base["min_attempts"] = max(1, _as_int(base.get("min_attempts"), 2))
    return base


# ---------------------------------------------------------------------------
# Снимки данных
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SkillNodeData:
    """Узел графа: домен (kind='domain') или навык (kind='skill')."""

    id: int
    code: str
    title: str
    description: str = ""
    subject_code: str = DEFAULT_SUBJECT
    exam_type: str | None = None
    kind: str = SKILL_KIND
    parent_id: int | None = None
    parent_code: str | None = None
    topic_id: int | None = None
    topic_code: str | None = None
    topic_title: str | None = None
    difficulty: int = 2
    order_index: int = 0
    mastery_criteria: Mapping[str, Any] = field(default_factory=dict)
    is_active: bool = True

    # -- удобные пороги ---------------------------------------------------
    @property
    def is_domain(self) -> bool:
        return self.kind == DOMAIN_KIND

    @property
    def is_skill(self) -> bool:
        return self.kind != DOMAIN_KIND

    @property
    def criteria(self) -> dict[str, Any]:
        return normalize_criteria(self.mastery_criteria)

    @property
    def strong_threshold(self) -> float:
        return float(self.criteria["strong"])

    @property
    def weak_threshold(self) -> float:
        return float(self.criteria["weak"])

    @property
    def min_attempts(self) -> int:
        return int(self.criteria["min_attempts"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "code": self.code,
            "title": self.title,
            "description": self.description,
            "subject_code": self.subject_code,
            "exam_type": self.exam_type,
            "kind": self.kind,
            "parent_id": self.parent_id,
            "parent_code": self.parent_code,
            "topic_id": self.topic_id,
            "topic_code": self.topic_code,
            "topic_title": self.topic_title,
            "difficulty": self.difficulty,
            "order_index": self.order_index,
            "mastery_criteria": self.criteria,
            "is_active": self.is_active,
        }


@dataclass(frozen=True)
class TaskSkillLinkData:
    """Связь задания с навыком (task_id — строка UUID либо slug в content-режиме)."""

    task_id: str
    skill_code: str
    skill_id: int | None
    weight: float = 1.0
    is_primary: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "skill_code": self.skill_code,
            "skill_id": self.skill_id,
            "weight": self.weight,
            "is_primary": self.is_primary,
        }


@dataclass(frozen=True)
class DependencyData:
    """Ребро «навык зависит от prerequisite»."""

    skill_code: str
    prerequisite_code: str
    strength: str = "required"

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_code": self.skill_code,
            "prerequisite_code": self.prerequisite_code,
            "strength": self.strength,
        }


# ---------------------------------------------------------------------------
# Граф
# ---------------------------------------------------------------------------
class SkillGraph:
    """Неизменяемый граф навыков с алгоритмами зависимостей."""

    def __init__(
        self,
        nodes: Iterable[SkillNodeData],
        dependencies: Iterable[DependencyData] = (),
        task_links: Iterable[TaskSkillLinkData] = (),
        *,
        version: str = "",
        subject_code: str = DEFAULT_SUBJECT,
    ) -> None:
        self.version = version or "1.0"
        self.subject_code = subject_code or DEFAULT_SUBJECT
        node_list = sorted(nodes, key=lambda n: (n.order_index, n.id, n.code))
        self.nodes: tuple[SkillNodeData, ...] = tuple(node_list)
        self.nodes_by_id: dict[int, SkillNodeData] = {n.id: n for n in node_list}
        self.nodes_by_code: dict[str, SkillNodeData] = {n.code: n for n in node_list}

        codes = set(self.nodes_by_code)
        required: dict[str, list[str]] = {}
        recommended: dict[str, list[str]] = {}
        clean_deps: list[DependencyData] = []
        seen_pairs: set[tuple[str, str]] = set()
        for dep in dependencies:
            if dep.skill_code not in codes or dep.prerequisite_code not in codes:
                continue
            if dep.skill_code == dep.prerequisite_code:
                continue
            if (dep.skill_code, dep.prerequisite_code) in seen_pairs:
                continue
            skill_node = self.nodes_by_code[dep.skill_code]
            prereq_node = self.nodes_by_code[dep.prerequisite_code]
            if not skill_node.is_skill or not prereq_node.is_skill:
                continue
            seen_pairs.add((dep.skill_code, dep.prerequisite_code))
            strength = dep.strength if dep.strength in DEPENDENCY_STRENGTHS else "required"
            clean_deps.append(
                DependencyData(
                    skill_code=dep.skill_code,
                    prerequisite_code=dep.prerequisite_code,
                    strength=strength,
                )
            )
            target = required if strength == "required" else recommended
            target.setdefault(dep.skill_code, []).append(dep.prerequisite_code)

        order_key = lambda code: (  # noqa: E731
            self.nodes_by_code[code].order_index,
            self.nodes_by_code[code].id,
            code,
        )
        self.dependencies: tuple[DependencyData, ...] = tuple(
            sorted(
                clean_deps,
                key=lambda d: (order_key(d.skill_code), order_key(d.prerequisite_code)),
            )
        )
        self._required: dict[str, tuple[str, ...]] = {
            code: tuple(sorted(set(values), key=order_key))
            for code, values in required.items()
        }
        self._recommended: dict[str, tuple[str, ...]] = {
            code: tuple(sorted(set(values), key=order_key))
            for code, values in recommended.items()
        }
        dependents: dict[str, list[str]] = {}
        for dep in self.dependencies:
            if dep.strength == "required":
                dependents.setdefault(dep.prerequisite_code, []).append(dep.skill_code)
        self._required_dependents: dict[str, tuple[str, ...]] = {
            code: tuple(sorted(set(values), key=order_key))
            for code, values in dependents.items()
        }

        by_task: dict[str, list[TaskSkillLinkData]] = {}
        for link in task_links:
            if link.skill_code not in codes:
                continue
            if not self.nodes_by_code[link.skill_code].is_skill:
                continue
            by_task.setdefault(str(link.task_id), []).append(
                TaskSkillLinkData(
                    task_id=str(link.task_id),
                    skill_code=link.skill_code,
                    skill_id=link.skill_id,
                    weight=_as_float(link.weight, 1.0),
                    is_primary=bool(link.is_primary),
                )
            )
        self.task_links: dict[str, tuple[TaskSkillLinkData, ...]] = {}
        for task_id, links in by_task.items():
            ordered = sorted(
                links,
                key=lambda l: (
                    0 if l.is_primary else 1,
                    -l.weight,
                    order_key(l.skill_code),
                ),
            )
            self.task_links[task_id] = tuple(ordered)

        tasks_by_skill: dict[str, list[TaskSkillLinkData]] = {}
        for task_id, links in self.task_links.items():
            for link in links:
                if link.is_primary:
                    tasks_by_skill.setdefault(link.skill_code, []).append(link)
        self._primary_tasks: dict[str, tuple[TaskSkillLinkData, ...]] = {
            code: tuple(
                sorted(values, key=lambda l: (l.task_id,))
            )
            for code, values in tasks_by_skill.items()
        }

    # -- базовые доступы ---------------------------------------------------
    def get(self, code: str | None) -> SkillNodeData | None:
        if code is None:
            return None
        return self.nodes_by_code.get(code)

    def skills(
        self,
        exam_type: str | None = None,
        subject_code: str | None = None,
        *,
        include_inactive: bool = False,
    ) -> list[SkillNodeData]:
        """Навыки (kind='skill'), опционально отфильтрованные по экзамену/предмету."""
        result: list[SkillNodeData] = []
        for node in self.nodes:
            if not node.is_skill:
                continue
            if not include_inactive and not node.is_active:
                continue
            if exam_type is not None and node.exam_type != exam_type:
                continue
            if subject_code is not None and node.subject_code != subject_code:
                continue
            result.append(node)
        return sorted(result, key=lambda n: (n.order_index, n.id, n.code))

    def domains(self, subject_code: str | None = None) -> list[SkillNodeData]:
        return [
            n
            for n in sorted(self.nodes, key=lambda n: (n.order_index, n.id))
            if n.is_domain and (subject_code is None or n.subject_code == subject_code)
        ]

    def task_ids(self) -> list[str]:
        return sorted(self.task_links)

    def links_for_task(self, task_id: str | uuid.UUID) -> list[TaskSkillLinkData]:
        return list(self.task_links.get(str(task_id), ()))

    def primary_skill_code(self, task_id: str | uuid.UUID) -> str | None:
        links = self.task_links.get(str(task_id), ())
        for link in links:
            if link.is_primary:
                return link.skill_code
        return links[0].skill_code if links else None

    def primary_skill(self, task_id: str | uuid.UUID) -> SkillNodeData | None:
        return self.get(self.primary_skill_code(task_id))

    def tasks_for_skill(self, code: str, *, primary_only: bool = True) -> list[str]:
        if primary_only:
            return [link.task_id for link in self._primary_tasks.get(code, ())]
        return sorted(
            task_id
            for task_id, links in self.task_links.items()
            if any(link.skill_code == code for link in links)
        )

    # -- зависимости -------------------------------------------------------
    def required_prerequisites(self, code: str) -> list[str]:
        return list(self._required.get(code, ()))

    def recommended_prerequisites(self, code: str) -> list[str]:
        return list(self._recommended.get(code, ()))

    def prerequisite_closure(
        self,
        code: str,
        *,
        include_recommended: bool = False,
        transitive: bool = True,
    ) -> list[str]:
        """Коды prerequisite-навыков (без самого ``code``), от базовых к прямым.

        При ``include_recommended=True`` учитываются и recommended-рёбра.
        Порядок детерминирован: сначала более глубокие предпосылки.
        """
        if code not in self.nodes_by_code:
            return []
        direct: list[str] = []
        for prereq in self._required.get(code, ()):
            if prereq not in direct:
                direct.append(prereq)
        if include_recommended:
            for prereq in self._recommended.get(code, ()):
                if prereq not in direct:
                    direct.append(prereq)
        if not transitive:
            return direct

        result: list[str] = []
        visited: set[str] = {code}

        def visit(current: str) -> None:
            prereqs = list(self._required.get(current, ()))
            if include_recommended:
                for p in self._recommended.get(current, ()):
                    if p not in prereqs:
                        prereqs.append(p)
            for prereq in prereqs:
                if prereq in visited:
                    continue
                visited.add(prereq)
                visit(prereq)
                if prereq != code and prereq not in result:
                    result.append(prereq)

        visit(code)
        return result

    def dependents(
        self,
        code: str,
        *,
        transitive: bool = False,
        required_only: bool = True,
    ) -> list[str]:
        """Навыки, для которых ``code`` является prerequisite."""
        if code not in self.nodes_by_code:
            return []
        dependents_required = self._required_dependents

        def direct(current: str) -> list[str]:
            if required_only:
                return list(dependents_required.get(current, ()))
            result: list[str] = []
            for dep in self.dependencies:
                if dep.prerequisite_code == current and dep.skill_code not in result:
                    result.append(dep.skill_code)
            return sorted(result, key=lambda c: (self.nodes_by_code[c].order_index, c))

        if not transitive:
            return direct(code)

        order: list[str] = []
        visited: set[str] = {code}
        stack = list(direct(code))

        def visit(current: str) -> None:
            for child in direct(current):
                if child in visited:
                    continue
                visited.add(child)
                visit(child)
                if child not in order:
                    order.append(child)

        for child in stack:
            if child in visited:
                continue
            visited.add(child)
            visit(child)
            if child not in order:
                order.append(child)
        return order

    def is_foundational(self, code: str) -> bool:
        """Нет обязательных prerequisite-навыков (базовый навык)."""
        return not self._required.get(code)

    def topological_order(
        self,
        codes: Iterable[str] | None = None,
        *,
        exam_type: str | None = None,
    ) -> list[SkillNodeData]:
        """Топологический порядок навыков (prerequisite раньше зависимого)."""
        import heapq

        if codes is None:
            selected = {
                n.code
                for n in self.nodes
                if n.is_skill and (exam_type is None or n.exam_type == exam_type)
            }
        else:
            selected = {c for c in codes if c in self.nodes_by_code and self.nodes_by_code[c].is_skill}

        indegree: dict[str, int] = {code: 0 for code in selected}
        children: dict[str, list[str]] = {code: [] for code in selected}
        # Учитываем все рёбра (required + recommended): topological order должен
        # соблюдать любое отношение «prerequisite раньше зависимого».
        for dep in self.dependencies:
            if dep.skill_code in selected and dep.prerequisite_code in selected:
                indegree[dep.skill_code] += 1
                children[dep.prerequisite_code].append(dep.skill_code)

        def key(code: str) -> tuple[int, int, str]:
            node = self.nodes_by_code[code]
            return (node.order_index, node.id, code)

        heap = [key(code) for code, deg in indegree.items() if deg == 0]
        heapq.heapify(heap)
        order: list[SkillNodeData] = []
        while heap:
            _order_index, _id, code = heapq.heappop(heap)
            order.append(self.nodes_by_code[code])
            for child in children[code]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    heapq.heappush(heap, key(child))
        if len(order) < len(selected):
            # Цикл (не должен возникать после валидации) — добавляем остаток детерминированно.
            emitted = {n.code for n in order}
            for code in sorted(selected - emitted, key=key):
                order.append(self.nodes_by_code[code])
        return order

    def export(self) -> dict[str, Any]:
        """JSON-экспорт графа (id, коды, зависимости, связи заданий)."""
        tasks: dict[str, list[dict[str, Any]]] = {}
        for task_id in sorted(self.task_links):
            tasks[task_id] = [
                {
                    "skill_code": link.skill_code,
                    "weight": link.weight,
                    "is_primary": link.is_primary,
                }
                for link in self.task_links[task_id]
            ]
        return {
            "version": self.version,
            "subject_code": self.subject_code,
            "nodes": [node.to_dict() for node in self.nodes],
            "skills": [node.to_dict() for node in self.skills()],
            "domains": [node.to_dict() for node in self.domains()],
            "dependencies": [dep.to_dict() for dep in self.dependencies],
            "task_skill_links": tasks,
            "counts": {
                "domains": len(self.domains()),
                "skills": len(self.skills()),
                "dependencies": len(self.dependencies),
                "tasks": len(self.task_links),
            },
        }

    to_dict = export

    # -- content-режим (без БД) --------------------------------------------
    @classmethod
    def from_content(
        cls,
        content_dir: str | Path | None = None,
        *,
        exam_type: str | None = None,
    ) -> "SkillGraph":
        """Собрать граф из ``content/skill_graph.json`` + topics/tasks.

        В content-режиме id назначаются последовательно (домены, затем навыки),
        а task_id = slug задания. Используется в тестах и для оффлайн-проверки.
        """
        base = Path(content_dir) if content_dir is not None else DEFAULT_CONTENT_DIR
        if base.is_file():
            base = base.parent
        graph_file = base if base.suffix == ".json" else base / "skill_graph.json"
        if not graph_file.exists():
            return cls([], [], [])
        raw = json.loads(graph_file.read_text(encoding="utf-8"))

        topic_info: dict[str, dict[str, Any]] = {}
        topics_path = graph_file.parent / "topics.json"
        if topics_path.exists():
            try:
                for row in json.loads(topics_path.read_text(encoding="utf-8")):
                    topic_info[str(row.get("code"))] = row
            except (ValueError, TypeError):
                pass

        nodes: list[SkillNodeData] = []
        code_to_id: dict[str, int] = {}
        domain_id_by_code: dict[str, int] = {}
        next_id = 1
        for domain in raw.get("domains") or []:
            code = str(domain.get("code") or "").strip()
            if not code:
                continue
            node = SkillNodeData(
                id=next_id,
                code=code,
                title=str(domain.get("title") or code),
                description=str(domain.get("description") or ""),
                subject_code=str(raw.get("subject_code") or DEFAULT_SUBJECT),
                exam_type=None,
                kind=DOMAIN_KIND,
                parent_id=None,
                difficulty=1,
                order_index=_as_int(domain.get("order_index"), next_id),
                mastery_criteria={},
                is_active=bool(domain.get("is_active", True)),
            )
            nodes.append(node)
            code_to_id[code] = next_id
            domain_id_by_code[code] = next_id
            next_id += 1

        for item in raw.get("skills") or []:
            code = str(item.get("code") or "").strip()
            if not code:
                continue
            domain_code = item.get("domain_code")
            topic_code = item.get("topic_code")
            topic = topic_info.get(str(topic_code)) if topic_code is not None else None
            exam = str(item.get("exam_type") or item.get("exam_scope") or "").lower() or None
            if exam_type is not None and exam != exam_type:
                # id всё равно нужен для корректных ссылок; пропуск на этапе фильтрации.
                pass
            node = SkillNodeData(
                id=next_id,
                code=code,
                title=str(item.get("title") or code),
                description=str(item.get("description") or ""),
                subject_code=str(item.get("subject_code") or raw.get("subject_code") or DEFAULT_SUBJECT),
                exam_type=exam,
                kind=SKILL_KIND,
                parent_id=domain_id_by_code.get(str(domain_code)) if domain_code else None,
                parent_code=str(domain_code) if domain_code else None,
                topic_id=_as_int(topic.get("id"), 0) if topic is not None else None,
                topic_code=str(topic_code) if topic_code is not None else None,
                topic_title=str(topic.get("title")) if topic is not None else None,
                difficulty=max(1, min(5, _as_int(item.get("difficulty"), 2))),
                order_index=_as_int(item.get("order_index"), next_id),
                mastery_criteria=normalize_criteria(item.get("mastery_criteria")),
                is_active=bool(item.get("is_active", True)),
            )
            nodes.append(node)
            code_to_id[code] = next_id
            next_id += 1

        dependencies = [
            DependencyData(
                skill_code=str(dep.get("skill_code") or ""),
                prerequisite_code=str(dep.get("prerequisite_code") or ""),
                strength=str(dep.get("strength") or "required"),
            )
            for dep in (raw.get("dependencies") or [])
            if dep.get("skill_code") and dep.get("prerequisite_code")
        ]

        links: list[TaskSkillLinkData] = []
        for slug, entries in (raw.get("task_skill_links") or {}).items():
            for entry in entries or []:
                skill_code = str(entry.get("skill_code") or entry.get("code") or "")
                if not skill_code:
                    continue
                links.append(
                    TaskSkillLinkData(
                        task_id=str(slug),
                        skill_code=skill_code,
                        skill_id=code_to_id.get(skill_code),
                        weight=_as_float(entry.get("weight"), 1.0),
                        is_primary=bool(entry.get("is_primary", True)),
                    )
                )

        graph = cls(
            nodes,
            dependencies,
            links,
            version=str(raw.get("version") or "1.0"),
            subject_code=str(raw.get("subject_code") or DEFAULT_SUBJECT),
        )
        if exam_type is not None:
            allowed = {
                n.code
                for n in graph.nodes
                if n.is_skill and n.exam_type == exam_type
            }
            filtered_links = [
                link
                for task_id, task_links in graph.task_links.items()
                for link in task_links
                if link.skill_code in allowed
            ]
            graph = cls(
                [n for n in graph.nodes if n.is_domain or n.code in allowed],
                [d for d in graph.dependencies if d.skill_code in allowed and d.prerequisite_code in allowed],
                filtered_links,
                version=graph.version,
                subject_code=graph.subject_code,
            )
        return graph


# ---------------------------------------------------------------------------
# Кэш и загрузка из БД
# ---------------------------------------------------------------------------
_GRAPH_CACHE: dict[tuple[str, str, int, str], SkillGraph] = {}


def invalidate_skill_graph_cache() -> None:
    """Сбросить кэш графа (после seed/изменения навыков, в тестах)."""
    _GRAPH_CACHE.clear()


def _cache_scope(db: AsyncSession) -> tuple[int, str]:
    bind = getattr(db, "bind", None)
    if bind is None:
        try:
            bind = db.get_bind()
        except Exception:  # pragma: no cover - defensive
            return (0, "")
    url = ""
    try:
        url = str(getattr(bind, "url", ""))
    except Exception:  # pragma: no cover
        url = ""
    return (id(bind), url)


async def load_skill_graph(
    db: AsyncSession,
    *,
    exam_type: str | None = None,
    subject_code: str = DEFAULT_SUBJECT,
    refresh: bool = False,
) -> SkillGraph:
    """Загрузить граф из БД (с кэшем на процесс).

    ``exam_type=None`` — все навыки предмета (ОГЭ+ЕГЭ). Пустой/незасеянный граф
    не кэшируется, чтобы после seed в том же процессе подхватились новые данные.
    """
    key = (exam_type or "*", subject_code, *_cache_scope(db))
    if not refresh and key in _GRAPH_CACHE:
        return _GRAPH_CACHE[key]

    from app.models import SkillDependency, SkillNode, TaskSkillLink, Topic

    node_stmt = select(SkillNode).where(
        SkillNode.is_active.is_(True), SkillNode.subject_code == subject_code
    )
    if exam_type is not None:
        node_stmt = node_stmt.where(
            (SkillNode.exam_type == exam_type) | (SkillNode.exam_type.is_(None))
        )
    node_rows = (await db.scalars(node_stmt)).all()
    node_ids = [row.id for row in node_rows]

    topic_rows = (
        await db.scalars(select(Topic).where(Topic.subject_code == subject_code))
    ).all()
    topics: dict[int, Topic] = {row.id: row for row in topic_rows}

    dep_rows: list[SkillDependency] = []
    link_rows: list[TaskSkillLink] = []
    if node_ids:
        dep_rows = list(
            (
                await db.scalars(
                    select(SkillDependency).where(
                        SkillDependency.skill_id.in_(node_ids),
                        SkillDependency.prerequisite_id.in_(node_ids),
                    )
                )
            ).all()
        )
        link_rows = list(
            (
                await db.scalars(
                    select(TaskSkillLink).where(TaskSkillLink.skill_id.in_(node_ids))
                )
            ).all()
        )

    id_by_code = {row.code: row.id for row in node_rows}
    code_by_id = {row.id: row.code for row in node_rows}

    nodes: list[SkillNodeData] = []
    for row in node_rows:
        topic = topics.get(row.topic_id) if row.topic_id is not None else None
        parent_code = code_by_id.get(row.parent_id) if row.parent_id is not None else None
        nodes.append(
            SkillNodeData(
                id=int(row.id),
                code=row.code,
                title=row.title,
                description=row.description or "",
                subject_code=row.subject_code or subject_code,
                exam_type=row.exam_type,
                kind=row.kind or SKILL_KIND,
                parent_id=row.parent_id,
                parent_code=parent_code,
                topic_id=row.topic_id,
                topic_code=topic.code if topic is not None else None,
                topic_title=topic.title if topic is not None else None,
                difficulty=int(row.difficulty or 2),
                order_index=int(row.order_index or 0),
                mastery_criteria=normalize_criteria(row.mastery_criteria),
                is_active=bool(row.is_active),
            )
        )

    dependencies = [
        DependencyData(
            skill_code=code_by_id[row.skill_id],
            prerequisite_code=code_by_id[row.prerequisite_id],
            strength=row.strength or "required",
        )
        for row in dep_rows
        if row.skill_id in code_by_id and row.prerequisite_id in code_by_id
    ]
    links = [
        TaskSkillLinkData(
            task_id=str(row.task_id),
            skill_code=code_by_id[row.skill_id],
            skill_id=row.skill_id,
            weight=_as_float(row.weight, 1.0),
            is_primary=bool(row.is_primary),
        )
        for row in link_rows
        if row.skill_id in code_by_id
    ]

    graph = SkillGraph(
        nodes,
        dependencies,
        links,
        version="db",
        subject_code=subject_code,
    )
    if graph.skills(exam_type=exam_type) and graph.task_links:
        _GRAPH_CACHE[key] = graph
    return graph


# ---------------------------------------------------------------------------
# Валидация контента (seed + тесты)
# ---------------------------------------------------------------------------
@dataclass
class GraphContentValidation:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    domain_count: int = 0
    skill_count: int = 0
    dependency_count: int = 0
    mapped_tasks: int = 0
    total_tasks: int = 0
    unmapped_task_slugs: list[str] = field(default_factory=list)
    missing_task_slugs: list[str] = field(default_factory=list)
    task_exam_types: dict[str, str] = field(default_factory=dict)
    task_topic_codes: dict[str, str] = field(default_factory=dict)
    skills_without_tasks: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def load_content_files(
    content_dir: str | Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], Path]:
    """Прочитать skill_graph.json, tasks.json, topics.json из каталога контента."""
    base = Path(content_dir) if content_dir is not None else DEFAULT_CONTENT_DIR
    if base.is_file():
        base = base.parent
    if not base.exists():
        raise FileNotFoundError(f"Каталог контента не найден: {base}")

    def _load(name: str) -> Any:
        path = base / name
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    graph_raw = _load("skill_graph.json")
    tasks_raw = _load("tasks.json") or []
    topics_raw = _load("topics.json") or []
    if not isinstance(graph_raw, dict):
        raise FileNotFoundError(f"Не найден или повреждён {base / 'skill_graph.json'}")
    return graph_raw, list(tasks_raw), list(topics_raw), base


def validate_skill_graph_content(content_dir: str | Path | None = None) -> GraphContentValidation:
    """Проверить skill_graph.json на согласованность с tasks.json/topics.json."""
    report = GraphContentValidation()
    try:
        raw, tasks, topics, _base = load_content_files(content_dir)
    except (FileNotFoundError, ValueError) as exc:
        report.errors.append(str(exc))
        return report

    topic_by_code: dict[str, dict[str, Any]] = {}
    for topic in topics:
        code = str(topic.get("code") or "")
        if code:
            topic_by_code[code] = topic
        else:
            report.errors.append("topics.json: тема без code")
    tasks_by_slug: dict[str, dict[str, Any]] = {}
    for task in tasks:
        slug = str(task.get("slug") or "")
        if not slug:
            report.errors.append("tasks.json: задание без slug")
            continue
        tasks_by_slug[slug] = task
    report.total_tasks = len(tasks_by_slug)
    report.task_exam_types = {
        slug: str(task.get("exam_type") or "") for slug, task in tasks_by_slug.items()
    }
    report.task_topic_codes = {
        slug: str(task.get("topic_code") or "") for slug, task in tasks_by_slug.items()
    }

    domains = raw.get("domains") or []
    skills = raw.get("skills") or []
    dependencies = raw.get("dependencies") or []
    task_links = raw.get("task_skill_links") or {}
    graph_subject = str(raw.get("subject_code") or DEFAULT_SUBJECT)

    domain_codes: set[str] = set()
    for domain in domains:
        code = str(domain.get("code") or "").strip()
        if not code:
            report.errors.append("домен без code")
            continue
        if code in domain_codes:
            report.errors.append(f"дублирующийся домен: {code}")
        domain_codes.add(code)
    report.domain_count = len(domain_codes)

    skill_codes: set[str] = set()
    skill_exam: dict[str, str] = {}
    skill_topic: dict[str, str] = {}
    for item in skills:
        code = str(item.get("code") or "").strip()
        if not code:
            report.errors.append("навык без code")
            continue
        if code in skill_codes:
            report.errors.append(f"дублирующийся навык: {code}")
        skill_codes.add(code)
        exam = str(item.get("exam_type") or "").lower()
        scope = str(item.get("exam_scope") or "").lower()
        if exam not in EXAM_TYPES:
            report.errors.append(f"{code}: exam_type должен быть oge|ege, получено {exam!r}")
        if scope and exam and scope != exam:
            report.errors.append(f"{code}: exam_scope={scope!r} не совпадает с exam_type={exam!r}")
        skill_exam[code] = exam
        if not str(item.get("title") or "").strip():
            report.errors.append(f"{code}: пустой title")
        if not str(item.get("description") or "").strip():
            report.errors.append(f"{code}: пустое description")
        topic_code = str(item.get("topic_code") or "")
        topic = topic_by_code.get(topic_code)
        if topic is None:
            report.errors.append(f"{code}: topic_code={topic_code!r} отсутствует в topics.json")
        else:
            if str(topic.get("exam_type") or "") != exam:
                report.errors.append(
                    f"{code}: тема {topic_code!r} относится к {topic.get('exam_type')!r}, а навык — к {exam!r}"
                )
            if str(topic.get("subject_code") or DEFAULT_SUBJECT) != graph_subject:
                report.errors.append(f"{code}: тема {topic_code!r} другого предмета")
        skill_topic[code] = topic_code
        domain_code = item.get("domain_code")
        if domain_code and str(domain_code) not in domain_codes:
            report.errors.append(f"{code}: domain_code={domain_code!r} не найден")
        difficulty = item.get("difficulty")
        if not isinstance(difficulty, int) or not (1 <= difficulty <= 5):
            report.errors.append(f"{code}: difficulty должна быть целым 1..5")
        if not isinstance(item.get("order_index", 0), int):
            report.errors.append(f"{code}: order_index должен быть целым")
        criteria = item.get("mastery_criteria")
        if not isinstance(criteria, dict):
            report.errors.append(f"{code}: mastery_criteria должен быть объектом")
        else:
            try:
                strong = float(criteria.get("strong"))
                weak = float(criteria.get("weak"))
                min_attempts = int(criteria.get("min_attempts"))
            except (TypeError, ValueError):
                report.errors.append(f"{code}: mastery_criteria должен содержать strong/weak/min_attempts")
            else:
                if not (0 < weak < strong <= 1):
                    report.errors.append(f"{code}: mastery_criteria требует 0 < weak < strong <= 1")
                if min_attempts < 1:
                    report.errors.append(f"{code}: min_attempts должен быть >= 1")
        if not bool(item.get("is_primary", True)):
            report.warnings.append(f"{code}: is_primary=false у навыка (ожидается true)")
    report.skill_count = len(skill_codes)

    # Зависимости
    seen_dep_pairs: set[tuple[str, str]] = set()
    dep_edges: list[tuple[str, str]] = []
    for dep in dependencies:
        skill_code = str(dep.get("skill_code") or "")
        prereq_code = str(dep.get("prerequisite_code") or "")
        strength = str(dep.get("strength") or "required")
        if skill_code not in skill_codes:
            report.errors.append(f"dependency: skill_code={skill_code!r} не найден")
            continue
        if prereq_code not in skill_codes:
            report.errors.append(f"dependency: prerequisite_code={prereq_code!r} не найден")
            continue
        if skill_code == prereq_code:
            report.errors.append(f"dependency: {skill_code} зависит от самого себя")
            continue
        if (skill_code, prereq_code) in seen_dep_pairs:
            report.errors.append(f"dependency: дубль {skill_code} <- {prereq_code}")
            continue
        seen_dep_pairs.add((skill_code, prereq_code))
        if strength not in DEPENDENCY_STRENGTHS:
            report.errors.append(f"dependency {skill_code} <- {prereq_code}: strength={strength!r}")
            continue
        if skill_exam.get(skill_code) != skill_exam.get(prereq_code):
            report.errors.append(
                f"dependency: {skill_code} ({skill_exam.get(skill_code)}) и "
                f"{prereq_code} ({skill_exam.get(prereq_code)}) из разных экзаменов"
            )
        dep_edges.append((skill_code, prereq_code))
    report.dependency_count = len(seen_dep_pairs)

    # Ацикличность
    indegree: dict[str, int] = {code: 0 for code in skill_codes}
    children: dict[str, list[str]] = {code: [] for code in skill_codes}
    for skill_code, prereq_code in dep_edges:
        indegree[skill_code] += 1
        children[prereq_code].append(skill_code)
    queue = [code for code, deg in indegree.items() if deg == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for child in children[current]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if visited != len(skill_codes):
        cyclic = sorted(code for code, deg in indegree.items() if deg > 0)
        report.errors.append(f"dependency: обнаружен цикл среди {cyclic}")

    # Связи заданий
    if not isinstance(task_links, dict):
        report.errors.append("task_skill_links должен быть объектом slug -> [links]")
        task_links = {}
    linked_slugs: set[str] = set()
    linked_skills: set[str] = set()
    for slug, entries in task_links.items():
        slug = str(slug)
        if not isinstance(entries, list) or not entries:
            report.errors.append(f"task_skill_links[{slug}]: ожидается непустой список")
            continue
        linked_slugs.add(slug)
        task = tasks_by_slug.get(slug)
        if task is None:
            report.missing_task_slugs.append(slug)
            report.warnings.append(
                f"задание {slug!r} указано в skill_graph.json, но отсутствует в tasks.json — "
                "связи будут созданы после добавления задания (seed пропустит его)"
            )
        has_primary = False
        seen_skill_for_task: set[str] = set()
        for entry in entries:
            skill_code = str(entry.get("skill_code") or "")
            is_primary = bool(entry.get("is_primary", True))
            try:
                weight = float(entry.get("weight", 1.0))
            except (TypeError, ValueError):
                weight = -1.0
            if skill_code not in skill_codes:
                report.errors.append(f"task_skill_links[{slug}]: skill_code={skill_code!r} не найден")
                continue
            if skill_code in seen_skill_for_task:
                report.errors.append(f"task_skill_links[{slug}]: дубль навыка {skill_code}")
                continue
            seen_skill_for_task.add(skill_code)
            linked_skills.add(skill_code)
            if weight <= 0:
                report.errors.append(f"task_skill_links[{slug}]: weight должен быть > 0")
            if is_primary:
                has_primary = True
                if task is not None:
                    if skill_exam.get(skill_code) != str(task.get("exam_type") or ""):
                        report.errors.append(
                            f"task_skill_links[{slug}]: первичный навык {skill_code} другого экзамена"
                        )
                    if skill_topic.get(skill_code) != str(task.get("topic_code") or ""):
                        report.warnings.append(
                            f"task_skill_links[{slug}]: тема первичного навыка {skill_code} "
                            f"({skill_topic.get(skill_code)}) не совпадает с темой задания "
                            f"({task.get('topic_code')})"
                        )
        if not has_primary:
            report.errors.append(f"task_skill_links[{slug}]: нет ни одной первичной связи (is_primary=true)")
    report.mapped_tasks = len(linked_slugs & set(tasks_by_slug))
    report.unmapped_task_slugs = sorted(set(tasks_by_slug) - linked_slugs)
    for slug in report.unmapped_task_slugs:
        report.errors.append(f"задание {slug!r} из tasks.json не привязано ни к одному навыку")
    report.skills_without_tasks = sorted(skill_codes - linked_skills)
    for code in report.skills_without_tasks:
        report.errors.append(f"навык {code!r} не привязан ни к одному заданию (slug)")
    return report


__all__ = [
    "CALIBRATION_VERSION",
    "DEFAULT_CONTENT_DIR",
    "DEFAULT_MASTERY_CRITERIA",
    "DEFAULT_SUBJECT",
    "DOMAIN_KIND",
    "DependencyData",
    "GraphContentValidation",
    "SKILL_KIND",
    "SkillGraph",
    "SkillNodeData",
    "TaskSkillLinkData",
    "invalidate_skill_graph_cache",
    "load_content_files",
    "load_skill_graph",
    "normalize_criteria",
    "validate_skill_graph_content",
]
