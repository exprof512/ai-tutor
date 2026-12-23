"""Идемпотентный сид правил Verification Engine.

Запуск (cwd=backend/):
    python -m scripts.seed_verification_rules
    python -m scripts.seed_verification_rules --force
    python -m scripts.seed_verification_rules --validate-only

Поведение:
* правило ищется по ``code``; задание — по ``task_slug`` (slug из tasks.json);
* отсутствующее правило создаётся;
* существующее правило БЕЗ ``--force`` не перезаписывается (админские правки
  expression/config/is_active сохраняются), счётчик ``unchanged``;
* с ``--force`` поля правила перезаписываются из файла (включая is_active);
* отсутствующее в БД задание → предупреждение и пропуск (сначала seed_content);
* ``commit=False`` по умолчанию — коммитит вызывающий (seed_all / CLI).

Для seed_all: ``await seed_verification_rules(db)`` (алиас ``seed_verification``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import Task, VerificationRule  # noqa: E402

CONTENT_PATH = BACKEND_DIR / "content" / "verification_rules.json"
TASKS_PATH = BACKEND_DIR / "content" / "tasks.json"

RULE_TYPES: frozenset[str] = frozenset(
    {
        "sympy_expression",
        "equation_roots",
        "symbolic_equivalence",
        "numeric_tolerance",
        "criteria_check",
        "domain_check",
    }
)
SOURCES: frozenset[str] = frozenset({"authored", "official", "admin"})
CODE_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]*$")
_RULE_EXPRESSION_TYPES = frozenset(
    {"sympy_expression", "equation_roots", "symbolic_equivalence", "numeric_tolerance"}
)


class VerificationRuleValidationError(ValueError):
    """Ошибка валидации content/verification_rules.json."""


@dataclass
class VerificationSeedReport:
    total: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"Правила проверки: всего={self.total}, создано={self.created}, "
            f"обновлено={self.updated}, без изменений={self.unchanged}, пропущено={self.skipped}"
        )


def _require_text(value: Any, where: str, *, max_len: int = 2000) -> str:
    if not isinstance(value, str) or not value.strip():
        raise VerificationRuleValidationError(f"{where}: ожидается непустая строка.")
    if len(value) > max_len:
        raise VerificationRuleValidationError(f"{where}: строка длиннее {max_len} символов.")
    return value.strip()


def validate_rules_payload(
    raw: Any,
    *,
    known_slugs: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Проверить структуру правил и вернуть нормализованный список.

    ``known_slugs`` (если задан) — множество slug'ов заданий из tasks.json;
    правило для неизвестного slug считается ошибкой контента.
    """
    if not isinstance(raw, list) or not raw:
        raise VerificationRuleValidationError("verification_rules.json: ожидается непустой массив правил.")
    seen_codes: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        where = f"rules[{index}]"
        if not isinstance(item, dict):
            raise VerificationRuleValidationError(f"{where}: ожидается объект.")
        code = _require_text(item.get("code"), f"{where}.code", max_len=80)
        if not CODE_RE.match(code):
            raise VerificationRuleValidationError(f"{where}: некорректный code '{code}'.")
        if code in seen_codes:
            raise VerificationRuleValidationError(f"verification_rules.json: дублирующийся code '{code}'.")
        seen_codes.add(code)

        task_slug = _require_text(item.get("task_slug"), f"{where}.task_slug", max_len=128)
        if known_slugs is not None and task_slug not in known_slugs:
            raise VerificationRuleValidationError(
                f"{where}: task_slug '{task_slug}' отсутствует в tasks.json."
            )

        rule_type = _require_text(item.get("rule_type"), f"{where}.rule_type", max_len=32)
        if rule_type not in RULE_TYPES:
            raise VerificationRuleValidationError(f"{where}: недопустимый rule_type '{rule_type}'.")

        expression = item.get("expression")
        if expression is not None:
            expression = _require_text(expression, f"{where}.expression", max_len=600)
        if rule_type in _RULE_EXPRESSION_TYPES and not expression:
            raise VerificationRuleValidationError(f"{where}: для {rule_type} требуется expression.")

        variable = item.get("variable")
        if variable is not None:
            variable = _require_text(variable, f"{where}.variable", max_len=16)

        expected = item.get("expected")
        try:
            json.dumps(expected, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise VerificationRuleValidationError(f"{where}.expected: не JSON-сериализуемо.") from exc

        config = item.get("config")
        if config is not None and not isinstance(config, dict):
            raise VerificationRuleValidationError(f"{where}.config: ожидается объект или null.")
        if isinstance(config, dict):
            try:
                json.dumps(config, ensure_ascii=False)
            except (TypeError, ValueError) as exc:
                raise VerificationRuleValidationError(f"{where}.config: не JSON-сериализуемо.") from exc
            tolerance = config.get("tolerance")
            if tolerance is not None and (
                isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or tolerance < 0
            ):
                raise VerificationRuleValidationError(f"{where}.config.tolerance: ожидается число >= 0.")
        if rule_type in {"domain_check", "criteria_check"} and config is None and expected is None:
            required_field = "config/expected" if rule_type == "domain_check" else "config.criteria/expected.criteria"
            raise VerificationRuleValidationError(f"{where}: для {rule_type} требуется {required_field}.")

        description = item.get("description") or ""
        if not isinstance(description, str):
            raise VerificationRuleValidationError(f"{where}.description: ожидается строка.")

        source = item.get("source") or "authored"
        if source not in SOURCES:
            raise VerificationRuleValidationError(f"{where}: недопустимый source '{source}'.")

        is_active = item.get("is_active", True)
        if not isinstance(is_active, bool):
            raise VerificationRuleValidationError(f"{where}.is_active: ожидается boolean.")

        subject_code = item.get("subject_code") or "math"
        if not isinstance(subject_code, str) or not subject_code.strip():
            raise VerificationRuleValidationError(f"{where}.subject_code: ожидается непустая строка.")

        cleaned.append(
            {
                "code": code,
                "task_slug": task_slug,
                "subject_code": subject_code.strip(),
                "rule_type": rule_type,
                "expression": expression,
                "variable": variable,
                "expected": expected,
                "config": config,
                "description": description.strip(),
                "source": source,
                "is_active": is_active,
            }
        )
    return cleaned


def load_rules(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Прочитать и провалидировать content/verification_rules.json."""
    target = Path(path) if path else CONTENT_PATH
    try:
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise VerificationRuleValidationError(f"Не найден файл правил: {target}") from exc
    except json.JSONDecodeError as exc:
        raise VerificationRuleValidationError(f"Некорректный JSON в {target}: {exc}") from exc
    return validate_rules_payload(raw)


def load_task_slugs(path: str | Path | None = None) -> set[str]:
    target = Path(path) if path else TASKS_PATH
    raw = json.loads(target.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, list):
        raise VerificationRuleValidationError("tasks.json: ожидается массив.")
    return {str(item["slug"]) for item in raw if isinstance(item, dict) and item.get("slug")}


def _values(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "subject_code": rule["subject_code"],
        "rule_type": rule["rule_type"],
        "expression": rule["expression"],
        "variable": rule["variable"],
        "expected": rule["expected"],
        "config": rule["config"],
        "description": rule["description"],
        "source": rule["source"],
        "is_active": rule["is_active"],
    }


def _existing_matches(row: Any, rule: dict[str, Any], task_id: Any) -> bool:
    if getattr(row, "task_id", None) != task_id:
        return False
    for key, value in _values(rule).items():
        if getattr(row, key, None) != value:
            return False
    return True


async def seed_verification_rules(
    db: Any,
    *,
    force: bool = False,
    commit: bool = False,
    content_path: str | Path | None = None,
    rules: list[dict[str, Any]] | None = None,
) -> VerificationSeedReport:
    """Идемпотентно создать/обновить правила проверки в БД.

    ``commit=False`` по умолчанию (делает flush). Для ``--force`` существующие
    правила перезаписываются значениями из файла; без него — не трогаются.
    """
    from sqlalchemy import select

    report = VerificationSeedReport()
    loaded = rules if rules is not None else load_rules(content_path)
    validated = validate_rules_payload(loaded)
    report.total = len(validated)

    for rule in validated:
        task = await db.scalar(select(Task).where(Task.slug == rule["task_slug"]))
        if task is None:
            report.skipped += 1
            report.warnings.append(
                f"{rule['code']}: задание '{rule['task_slug']}' не найдено в БД — "
                "сначала выполните seed_content; правило пропущено."
            )
            continue
        existing = await db.scalar(select(VerificationRule).where(VerificationRule.code == rule["code"]))
        if existing is None:
            row = VerificationRule(
                code=rule["code"],
                task_id=task.id,
                **_values(rule),
            )
            db.add(row)
            report.created += 1
            continue
        if not force:
            report.unchanged += 1
            continue
        if _existing_matches(existing, rule, task.id):
            report.unchanged += 1
            continue
        existing.task_id = task.id
        for key, value in _values(rule).items():
            setattr(existing, key, value)
        report.updated += 1

    await db.flush()
    if commit:
        await db.commit()
    return report


# Алиас для hook'а в seed_all.
seed_verification = seed_verification_rules


def _print_report(report: VerificationSeedReport) -> None:
    print(report.summary())
    for warning in report.warnings:
        print(f"WARNING: {warning}", file=sys.stderr)


def _run_validate_only(content_path: str | None) -> int:
    try:
        slugs = load_task_slugs()
        rules = validate_rules_payload(
            json.loads(Path(content_path or CONTENT_PATH).read_text(encoding="utf-8-sig")),
            known_slugs=slugs,
        )
    except (VerificationRuleValidationError, json.JSONDecodeError, OSError) as exc:
        print(f"Ошибка контента правил: {exc}", file=sys.stderr)
        return 2
    print(f"Правила проверки валидны: {len(rules)} шт., все task_slug найдены в tasks.json.")
    for rule in rules:
        print(f"  - {rule['code']} → {rule['task_slug']} [{rule['rule_type']}]")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Идемпотентный сид правил Verification Engine.")
    parser.add_argument("--force", action="store_true", help="Перезаписать существующие правила значениями из файла.")
    parser.add_argument("--content", default=None, help="Путь к verification_rules.json (по умолчанию backend/content).")
    parser.add_argument("--validate-only", action="store_true", help="Проверить JSON и slug'и, не подключаясь к БД.")
    args = parser.parse_args()

    if args.validate_only:
        return _run_validate_only(args.content)

    async def _main() -> int:
        from app.db.session import async_session_factory, dispose_engine

        try:
            async with async_session_factory() as session:
                try:
                    report = await seed_verification_rules(
                        session,
                        force=args.force,
                        commit=True,
                        content_path=args.content,
                    )
                except VerificationRuleValidationError as exc:
                    print(f"Ошибка контента правил: {exc}", file=sys.stderr)
                    return 2
            _print_report(report)
            return 0
        finally:
            await dispose_engine()

    return asyncio.run(_main())


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CONTENT_PATH",
    "RULE_TYPES",
    "SOURCES",
    "VerificationRuleValidationError",
    "VerificationSeedReport",
    "load_rules",
    "load_task_slugs",
    "seed_verification",
    "seed_verification_rules",
    "validate_rules_payload",
]
