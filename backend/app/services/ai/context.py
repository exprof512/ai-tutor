"""Контекст задания для AI-агентов (без зависимости от ORM).

``TaskContext`` собирается из ORM в сервисе тьютора/интеграции, поэтому
агенты и guard-ы тестируются без базы данных.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class TaskContext:
    statement: str
    topic_title: str = ""
    task_type: str = "short_answer"
    answer_format: str = "decimal"
    unit: str | None = None
    correct_answer: str = ""
    solution: str = ""
    concept_explanation: str = ""
    hint_ladder: list[str] = field(default_factory=list)
    criteria: Any = None
    choices: list[dict[str, str]] | None = None

    def hint_at(self, index: int) -> str | None:
        if 0 <= index < len(self.hint_ladder):
            return self.hint_ladder[index]
        return None


__all__ = ["TaskContext"]
