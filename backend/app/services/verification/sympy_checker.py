"""Безопасная программная проверка ответов через SymPy (Verification Level 2–3).

Модуль намеренно не использует ``eval``/``exec`` над пользовательским вводом.
Строка ответа проходит строгий токенизатор (белый список имён, операторов и
чисел), после чего передаётся в ``sympy.sympify`` с ограниченным ``locals``.
Дополнительные рубежи: лимит длины, лимит токенов, лимит вложенности скобок,
лимит показателя степени, запрет повторяющихся/вложенных возведений в степень,
таймаут на правило (daemon-thread) и перехват любых исключений.

Поддерживаемые типы правил (``verification_rules.rule_type``):

* ``sympy_expression`` — вычислить выражение правила и сравнить ответ ученика
  с точным значением (поддерживаются дроби, десятичные с запятой, радикалы);
* ``equation_roots`` — решить уравнение (``expression = 0`` или ``lhs = rhs``),
  проверить каждый корень подстановкой, полноту набора, лишние корни, ОДЗ,
  кратность/дубликаты и порядок;
* ``symbolic_equivalence`` — тождественность выражения ученика эталонному
  (``simplify(student - reference) == 0``), с ``allowed_forms``;
* ``numeric_tolerance`` — числовое сравнение с допуском;
* ``domain_check`` — ограничения на значение ответа (positive, range, ...);
* ``criteria_check`` — структурированные критерии (часть может требовать
  ручной проверки → ``confirmed=None``).

Каждая проверка возвращает ``RuleOutcome``:
``{confirmed, computed_answer, explanation, warnings, confidence, details}``.
"""

from __future__ import annotations

import math
import re
import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from typing import Any, Callable, Iterable, Sequence

import sympy

__all__ = [
    "DEFAULT_RULE_TIMEOUT_SECONDS",
    "ExpressionError",
    "MAX_RULE_EXPRESSION_LENGTH",
    "MAX_STUDENT_ANSWER_LENGTH",
    "RuleOutcome",
    "check_criteria_check",
    "check_domain_check",
    "check_equation_roots",
    "check_numeric_tolerance",
    "check_rule",
    "check_symbolic_equivalence",
    "check_sympy_expression",
    "parse_root_set",
    "parse_student_expression",
    "rule_type_of",
    "run_with_timeout",
]

# ---------------------------------------------------------------------------
# Лимиты безопасности
# ---------------------------------------------------------------------------

MAX_STUDENT_ANSWER_LENGTH = 256
MAX_RULE_EXPRESSION_LENGTH = 600
MAX_TOKENS = 96
MAX_NESTING_DEPTH = 12
MAX_POWER_COUNT = 4
MAX_EXPONENT_ABS = 60
MAX_NUMBER_LITERAL_LENGTH = 24
DEFAULT_TIMEOUT_SECONDS = 3.0
DEFAULT_RULE_TIMEOUT_SECONDS = DEFAULT_TIMEOUT_SECONDS

# Уверенность программной проверки (не 1.0 — SymPy не «100% эксперт»).
PROGRAMMATIC_CONFIDENCE = 0.97

STUDENT_FUNCTIONS: dict[str, Any] = {
    "sqrt": sympy.sqrt,
    "abs": sympy.Abs,
}
STUDENT_CONSTANTS: dict[str, Any] = {"pi": sympy.pi}
RULE_FUNCTIONS: dict[str, Any] = {
    "sqrt": sympy.sqrt,
    "abs": sympy.Abs,
    "Abs": sympy.Abs,
    "Rational": sympy.Rational,
    "Integer": sympy.Integer,
    "sin": sympy.sin,
    "cos": sympy.cos,
    "tan": sympy.tan,
    "log": sympy.log,
    "exp": sympy.exp,
}
RULE_CONSTANTS: dict[str, Any] = {"pi": sympy.pi, "E": sympy.E, "I": sympy.I}

RULE_TYPES: tuple[str, ...] = (
    "sympy_expression",
    "equation_roots",
    "symbolic_equivalence",
    "numeric_tolerance",
    "criteria_check",
    "domain_check",
)


class ExpressionError(ValueError):
    """Ответ/выражение отклонены безопасным парсером (не является кодом)."""


@dataclass
class RuleOutcome:
    """Структурированный результат одной проверки правила."""

    confirmed: bool | None
    computed_answer: str | None = None
    explanation: str = ""
    warnings: list[str] = field(default_factory=list)
    confidence: float | None = None
    details: dict[str, Any] = field(default_factory=dict)
    rule_code: str | None = None
    rule_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "confirmed": self.confirmed,
            "computed_answer": self.computed_answer,
            "explanation": self.explanation,
            "warnings": list(self.warnings),
            "confidence": self.confidence,
            "details": dict(self.details),
            "rule_code": self.rule_code,
            "rule_type": self.rule_type,
        }


# ---------------------------------------------------------------------------
# Мелкие helper'ы доступа к правилу (ORM-объект или dict)
# ---------------------------------------------------------------------------


def _get(rule: Any, key: str, default: Any = None) -> Any:
    if isinstance(rule, dict):
        return rule.get(key, default)
    return getattr(rule, key, default)


def rule_type_of(rule: Any) -> str:
    return str(_get(rule, "rule_type", "") or "")


def _config(rule: Any) -> dict[str, Any]:
    value = _get(rule, "config")
    return dict(value) if isinstance(value, dict) else {}


def _expected(rule: Any) -> Any:
    return _get(rule, "expected")


def _rule_code(rule: Any) -> str | None:
    value = _get(rule, "code")
    return str(value) if value else None


def _tolerance(value: Any, default: float) -> float:
    try:
        if value is None or isinstance(value, bool):
            return default
        parsed = float(value)
        if not math.isfinite(parsed):
            return default
        return min(max(parsed, 0.0), 1.0)
    except (TypeError, ValueError):
        return default


def _short(text: Any, limit: int = 80) -> str:
    value = str(text if text is not None else "").strip().replace("\n", " ")
    if len(value) > limit:
        return value[: limit - 1] + "…"
    return value


# ---------------------------------------------------------------------------
# Таймаут (SymPy может быть медленным; поток daemon, чтобы не блокировать выход)
# ---------------------------------------------------------------------------


def run_with_timeout(fn: Callable[[], Any], timeout_seconds: float) -> tuple[bool, Any]:
    """Выполнить ``fn`` с таймаутом. Возвращает ``(finished, value)``.

    При таймауте поток-исполнитель остаётся daemon-потоком и не блокирует
    завершение процесса. Исключение ``fn`` пробрасывается вызывающему.
    """
    if timeout_seconds is None or timeout_seconds <= 0:
        return True, fn()
    holder: dict[str, Any] = {}

    def _target() -> None:
        try:
            holder["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - переносим в вызывающий поток
            holder["error"] = exc

    thread = threading.Thread(target=_target, daemon=True, name="exam-tutor-sympy-check")
    thread.start()
    thread.join(timeout_seconds)
    if thread.is_alive():
        return False, None
    if "error" in holder:
        raise holder["error"]
    return True, holder.get("value")


# ---------------------------------------------------------------------------
# Безопасный парсер выражений
# ---------------------------------------------------------------------------

_TRANSLATION = str.maketrans(
    {
        "\u2212": "-",  # minus sign
        "\u2013": "-",  # en dash
        "\u2014": "-",  # em dash
        "\u2012": "-",
        "\u2010": "-",
        "\u2011": "-",
        "\ufe63": "-",
        "\uff0d": "-",
        "\u00d7": "*",  # ×
        "\u00b7": "*",  # ·
        "\u22c5": "*",  # ⋅
        "\u2217": "*",  # ∗
        "\u00f7": "/",  # ÷
        "\uff0f": "/",
    }
)
_DECIMAL_COMMA_RE = re.compile(r"(?<=\d),(?=\d)")
_TOKEN_RE = re.compile(
    r"(?P<space>\s+)"
    r"|(?P<number>(?:\d+(?:\.\d*)?|\.\d+))"
    r"|(?P<name>[A-Za-z][A-Za-z0-9_]*)"
    r"|(?P<op>\*\*|[+\-*/^(),])"
)
_POWER_RE = re.compile(r"\*\*")
_ROOT_PREFIX_RE = re.compile(r"^\s*(?:x|х|y|t)\s*(?:_?\d+)?\s*=\s*", re.IGNORECASE)


def _clean_input(text: Any) -> str:
    if text is None:
        return ""
    value = str(text).strip()
    if len(value) >= 2 and value.startswith("$") and value.endswith("$"):
        value = value[1:-1].strip()
    value = value.translate(_TRANSLATION)
    return value


def _tokenize(
    text: str,
    *,
    allowed_names: Iterable[str],
    functions: dict[str, Any],
    allow_comma: bool,
    role: str,
) -> list[tuple[str, str]]:
    """Строгий токенизатор. Бросает ExpressionError на всём неразрешённом."""
    allowed = set(allowed_names)
    function_names = set(functions)
    tokens: list[tuple[str, str]] = []
    pos = 0
    depth = 0
    length = len(text)
    while pos < length:
        match = _TOKEN_RE.match(text, pos)
        if match is None:
            raise ExpressionError(
                "Недопустимый символ в математическом выражении (разрешены цифры, "
                "буквы переменных, + − * / ^ ( ) и sqrt)."
            )
        pos = match.end()
        kind = match.lastgroup or ""
        raw = match.group(0)
        if kind == "space":
            continue
        if kind == "number":
            if len(raw) > MAX_NUMBER_LITERAL_LENGTH:
                raise ExpressionError("Слишком длинное число.")
            tokens.append(("number", raw))
        elif kind == "name":
            if len(raw) > 32 or raw not in allowed:
                raise ExpressionError(f"Недопустимое имя «{_short(raw, 24)}» в выражении.")
            tokens.append(("name", raw))
        else:
            op = raw
            if op == "^":
                op = "**"
            if op == ",":
                if not allow_comma:
                    raise ExpressionError("Запятая недопустима внутри выражения.")
            elif op == "(":
                depth += 1
                if depth > MAX_NESTING_DEPTH:
                    raise ExpressionError("Слишком глубокая вложенность скобок.")
            elif op == ")":
                depth -= 1
                if depth < 0:
                    raise ExpressionError("Лишняя закрывающая скобка.")
            elif op == "**":
                if sum(1 for k, v in tokens if k == "op" and v == "**") >= MAX_POWER_COUNT:
                    raise ExpressionError("Слишком много возведений в степень.")
            tokens.append(("op", op))
        if len(tokens) > MAX_TOKENS:
            raise ExpressionError("Слишком длинное выражение.")
    if depth != 0:
        raise ExpressionError("Незакрытая скобка в выражении.")
    if not tokens:
        raise ExpressionError("Пустое выражение.")
    if len(tokens) > MAX_TOKENS:
        raise ExpressionError("Слишком длинное выражение.")
    return tokens


def _validate_tokens(tokens: Sequence[tuple[str, str]], *, function_names: set[str]) -> None:
    """Проверки синтаксиса до sympify: степень, функции, края выражения."""
    if not tokens:
        raise ExpressionError("Пустое выражение.")
    first_kind, first_val = tokens[0]
    if first_kind == "op" and first_val not in ("+", "-", "("):
        raise ExpressionError("Выражение начинается со знака операции.")
    last_kind, last_val = tokens[-1]
    if last_kind == "op" and last_val != ")":
        raise ExpressionError("Выражение заканчивается знаком операции.")
    for index, (kind, value) in enumerate(tokens):
        if kind == "name" and value in function_names:
            if index + 1 >= len(tokens) or tokens[index + 1] != ("op", "("):
                raise ExpressionError(f"Функция {value} должна применяться к аргументу в скобках.")
        if kind == "op" and value == "**":
            # База степени: число, переменная/константа или скобочное выражение
            # без внутренних степеней. Это отсекает 9**9**9 и (9**9)**9 —
            # цепочки, которые SymPy пытается вычислить в огромное целое.
            if index == 0:
                raise ExpressionError("Перед знаком степени отсутствует основание.")
            previous_kind, previous_value = tokens[index - 1]
            if previous_kind == "op" and previous_value == ")":
                depth = 0
                cursor_open = index - 1
                while cursor_open >= 0:
                    open_kind, open_value = tokens[cursor_open]
                    if (open_kind, open_value) == ("op", ")"):
                        depth += 1
                    elif (open_kind, open_value) == ("op", "("):
                        depth -= 1
                        if depth == 0:
                            break
                    cursor_open -= 1
                inner_tokens = tokens[cursor_open + 1 : index - 1]
                if any(item == ("op", "**") for item in inner_tokens):
                    raise ExpressionError(
                        "Вложенные возведения в степень недопустимы (например, (9^9)^9)."
                    )
            elif previous_kind == "name":
                if previous_value in function_names:
                    raise ExpressionError("Функция не может быть основанием степени без аргумента.")
            elif previous_kind != "number":
                raise ExpressionError(
                    "Возведение в степень допускается только для числа, переменной "
                    "или выражения в скобках без степеней."
                )
            nxt = tokens[index + 1] if index + 1 < len(tokens) else None
            if nxt is None:
                raise ExpressionError("После знака степени отсутствует показатель.")
            sign = 1.0
            cursor = index + 1
            if nxt == ("op", "-") or nxt == ("op", "+"):
                sign = -1.0 if nxt[1] == "-" else 1.0
                cursor += 1
                nxt = tokens[cursor] if cursor < len(tokens) else None
            if nxt is None or nxt[0] != "number":
                raise ExpressionError("Показатель степени должен быть числом (например, x^2).")
            try:
                exponent = float(nxt[1]) * sign
            except ValueError as exc:  # pragma: no cover - number уже проверен
                raise ExpressionError("Некорректный показатель степени.") from exc
            if abs(exponent) > MAX_EXPONENT_ABS:
                raise ExpressionError("Слишком большой показатель степени.")
            after_exponent = cursor + 1
            if after_exponent < len(tokens) and tokens[after_exponent] == ("op", "**"):
                raise ExpressionError("Цепочка возведений в степень недопустима.")


def _insert_implicit_multiplication(
    tokens: Sequence[tuple[str, str]], *, function_names: set[str]
) -> str:
    """Собирает безопасную строку, добавляя ``*`` для 2sqrt(3), 2(3+4), (x+1)(x-1)."""
    parts: list[str] = []
    previous: tuple[str, str] | None = None
    for kind, value in tokens:
        if previous is not None:
            pk, pv = previous
            need_mul = False
            if pk == "number":
                need_mul = kind == "name" or (kind, value) == ("op", "(")
            elif pk == "op" and pv == ")":
                need_mul = kind in ("number", "name") or (kind, value) == ("op", "(")
            elif pk == "name":
                if pv in function_names:
                    need_mul = False
                else:
                    need_mul = kind in ("number", "name") or (kind, value) == ("op", "(")
            if need_mul:
                parts.append("*")
        parts.append(value)
        previous = (kind, value)
    return " ".join(parts)


def _parse_expression_text(
    text: Any,
    *,
    role: str,
    variables: Iterable[str] = (),
) -> sympy.Expr:
    """Безопасно разобрать математическое выражение (без eval пользовательского кода)."""
    raw = _clean_input(text)
    if not raw:
        raise ExpressionError("Пустое выражение.")
    if role == "student":
        if len(raw) > MAX_STUDENT_ANSWER_LENGTH:
            raise ExpressionError("Ответ слишком длинный.")
        raw = _DECIMAL_COMMA_RE.sub(".", raw)
        if raw.endswith(".") and not raw.endswith(".."):
            raw = raw[:-1].rstrip()
        functions = STUDENT_FUNCTIONS
        constants = STUDENT_CONSTANTS
        allow_comma = False
    else:
        if len(raw) > MAX_RULE_EXPRESSION_LENGTH:
            raise ExpressionError("Выражение правила слишком длинное.")
        functions = RULE_FUNCTIONS
        constants = RULE_CONSTANTS
        allow_comma = True

    variable_set = {str(v) for v in variables if str(v)}
    allowed_names = set(functions) | set(constants) | variable_set
    tokens = _tokenize(
        raw,
        allowed_names=allowed_names,
        functions=functions,
        allow_comma=allow_comma,
        role=role,
    )
    _validate_tokens(tokens, function_names=set(functions))
    sanitized = _insert_implicit_multiplication(tokens, function_names=set(functions))

    locals_map: dict[str, Any] = {name: func for name, func in functions.items() if name in allowed_names}
    for name in constants:
        if name in allowed_names:
            locals_map[name] = constants[name]
    for name in variable_set:
        if name not in locals_map:
            locals_map[name] = sympy.Symbol(name)

    try:
        expr = sympy.sympify(sanitized, locals=locals_map, evaluate=True)
    except (sympy.SympifyError, SyntaxError, TypeError, ValueError, ZeroDivisionError, OverflowError, RecursionError) as exc:
        raise ExpressionError("Не удалось разобрать математическое выражение.") from exc
    if not isinstance(expr, sympy.Expr):
        raise ExpressionError("Выражение не является математическим.")
    if expr.has(sympy.nan) or expr.has(sympy.zoo):
        raise ExpressionError("Выражение не определено.")
    return expr


def parse_student_expression(text: Any, *, variables: Iterable[str] = ()) -> sympy.Expr:
    """Публичный безопасный парсер ответа ученика (число/выражение)."""
    return _parse_expression_text(text, role="student", variables=variables)


def _parse_rule_expression(text: Any, *, variables: Iterable[str] = ()) -> sympy.Expr:
    return _parse_expression_text(text, role="rule", variables=variables)


def _evaluate_rule_expression(rule: Any, *, variables: Iterable[str] = (), allow_equation: bool = False) -> sympy.Expr:
    """Разобрать ``rule.expression``; для equation_roots допускается ``lhs = rhs``."""
    raw = _get(rule, "expression")
    if not isinstance(raw, str) or not raw.strip():
        raise ExpressionError("В правиле не задано expression.")
    text = _clean_input(raw)
    if allow_equation and "=" in text:
        if "==" in text or text.count("=") != 1:
            raise ExpressionError("Уравнение должно содержать ровно один знак '='.")
        left, right = text.split("=", 1)
        if not left.strip() or not right.strip():
            raise ExpressionError("Обе части уравнения должны быть непустыми.")
        return _parse_rule_expression(f"({left}) - ({right})", variables=variables)
    if "=" in text:
        raise ExpressionError("Знак '=' допустим только в equation_roots.")
    return _parse_rule_expression(text, variables=variables)


# ---------------------------------------------------------------------------
# Числовые helper'ы
# ---------------------------------------------------------------------------


def _complex_value(expr: Any) -> complex | None:
    """Действительное/комплексное значение числового выражения или None."""
    try:
        value = sympy.sympify(expr)
        if not isinstance(value, sympy.Expr):
            return None
        if value.has(sympy.zoo, sympy.nan, sympy.oo, -sympy.oo):
            return None
        if value.free_symbols:
            return None
        numeric = complex(sympy.N(value, 20))
        if math.isfinite(numeric.real) and math.isfinite(numeric.imag):
            return numeric
    except Exception:  # noqa: BLE001 - SymPy может бросить разные исключения
        return None
    return None


def _is_real_value(expr: Any, *, tolerance: float = 1e-9) -> bool:
    value = _complex_value(expr)
    return value is not None and abs(value.imag) <= tolerance


def _is_zero_value(expr: Any, tolerance: float = 1e-9) -> bool:
    """Проверить, что числовое выражение равно нулю (точно или в допуске)."""
    try:
        value = sympy.sympify(expr)
        if not isinstance(value, sympy.Expr):
            return False
        if value.has(sympy.zoo, sympy.nan, sympy.oo, -sympy.oo):
            return False
        if value == 0:
            return True
        if value.free_symbols:
            try:
                return sympy.simplify(value) == 0
            except Exception:  # noqa: BLE001 - sympy может бросить любое
                return False
        simplified = sympy.simplify(value)
        if simplified == 0:
            return True
        numeric = _complex_value(simplified)
        if numeric is None:
            numeric = _complex_value(value)
        return numeric is not None and abs(numeric) <= max(tolerance, 1e-12)
    except Exception:  # noqa: BLE001
        return False


def _expressions_equivalent(a: sympy.Expr, b: sympy.Expr, tolerance: float = 1e-9) -> bool:
    """Тождественность выражений: simplify/expand/cancel/trigsimp + числовой допуск."""
    try:
        difference = a - b
        if difference == 0:
            return True
        simplified = sympy.simplify(difference)
        if simplified == 0:
            return True
        expanded = sympy.simplify(sympy.expand(difference))
        if expanded == 0:
            return True
        try:
            cancelled = sympy.simplify(sympy.cancel(difference))
            if cancelled == 0:
                return True
        except Exception:  # noqa: BLE001 - cancel не для всех выражений
            pass
        try:
            trig = sympy.simplify(sympy.trigsimp(difference))
            if trig == 0:
                return True
        except Exception:  # noqa: BLE001
            pass
        if not difference.free_symbols:
            numeric = _complex_value(difference)
            if numeric is not None and abs(numeric) <= max(tolerance, 1e-12):
                return True
        return False
    except Exception:  # noqa: BLE001
        return False


def _format_number(value: Any) -> str:
    """Человекочитаемое представление: 1.4, 0.375, 570, 2*sqrt(3), 1/3."""
    try:
        expr = sympy.sympify(value)
        if not isinstance(expr, sympy.Expr):
            return str(expr)
        if expr.free_symbols:
            return sympy.sstr(expr)
        if expr.is_Integer:
            return str(int(expr))
        if expr.is_Rational:
            numerator, denominator = int(expr.p), int(expr.q)
            if denominator == 1:
                return str(numerator)
            rest = denominator
            for factor in (2, 5):
                while rest % factor == 0:
                    rest //= factor
            if rest == 1:
                with localcontext() as context:
                    context.prec = 30
                    decimal_value = Decimal(numerator) / Decimal(denominator)
                text = format(decimal_value, "f")
                if "." in text:
                    text = text.rstrip("0").rstrip(".")
                return text or "0"
            return f"{numerator}/{denominator}"
        if expr.is_Float:
            numeric = float(expr)
            if numeric.is_integer():
                return str(int(numeric))
            return format(numeric, ".12g")
        simplified = sympy.simplify(expr)
        return sympy.sstr(simplified)
    except Exception:  # noqa: BLE001
        return str(value)


def _dedupe_roots(roots: Sequence[sympy.Expr], tolerance: float = 1e-9) -> list[sympy.Expr]:
    unique: list[sympy.Expr] = []
    for root in roots:
        if not any(_expressions_equivalent(root, existing, tolerance) for existing in unique):
            unique.append(root)
    return unique


def _root_sort_key(root: sympy.Expr) -> tuple[float, float]:
    numeric = _complex_value(root)
    if numeric is None:
        return (float("inf"), float("inf"))
    return (numeric.real, numeric.imag)


def _sort_roots(roots: Sequence[sympy.Expr]) -> list[sympy.Expr]:
    return sorted(roots, key=_root_sort_key)


def _is_ascending(roots: Sequence[sympy.Expr], tolerance: float = 1e-9) -> bool:
    for left, right in zip(roots, roots[1:]):
        left_value, right_value = _complex_value(left), _complex_value(right)
        if left_value is None or right_value is None:
            return False
        if not (left_value.real < right_value.real - tolerance):
            return False
    return True


def _parse_expected_number(value: Any) -> sympy.Expr:
    """Разобрать число из ``expected`` (int/float/str) в точное выражение."""
    if isinstance(value, bool) or value is None:
        raise ExpressionError("Ожидаемое значение не является числом.")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ExpressionError("Ожидаемое значение не конечно.")
        # str(0.375) -> "0.375" -> Rational(3, 8), без двоичного шума.
        return _parse_rule_expression(str(value), variables=())
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ExpressionError("Пустое ожидаемое значение.")
        return _parse_rule_expression(text, variables=())
    raise ExpressionError("Ожидаемое значение должно быть числом или строкой.")


def _scalar_expected(rule: Any) -> Any:
    """Достать скалярное expected из dict/строки/числа; иначе None."""
    expected = _expected(rule)
    if isinstance(expected, dict):
        if "value" in expected:
            return expected["value"]
        return None
    if isinstance(expected, (list, tuple, set)):
        return None
    return expected


def _expected_tolerance(rule: Any) -> float | None:
    expected = _expected(rule)
    if isinstance(expected, dict) and "tolerance" in expected:
        return _tolerance(expected["tolerance"], 1e-9)
    return None


# ---------------------------------------------------------------------------
# sympy_expression
# ---------------------------------------------------------------------------


def check_sympy_expression(rule: Any, answer: Any) -> RuleOutcome:
    """Вычислить выражение правила и сравнить ответ ученика с точным значением."""
    code, rule_type = _rule_code(rule), "sympy_expression"
    config = _config(rule)
    tolerance = _tolerance(config.get("tolerance"), 1e-9)
    warnings: list[str] = []
    try:
        computed = _evaluate_rule_expression(rule, variables=())
    except ExpressionError as exc:
        return RuleOutcome(
            confirmed=None,
            computed_answer=None,
            explanation="Программная проверка недоступна: выражение правила некорректно.",
            warnings=[f"Правило {code or rule_type}: {exc}"],
            confidence=None,
            details={"error": "rule_expression", "message": str(exc)},
            rule_code=code,
            rule_type=rule_type,
        )
    if computed.free_symbols:
        return RuleOutcome(
            confirmed=None,
            computed_answer=None,
            explanation="Программная проверка недоступна: выражение правила содержит переменные.",
            warnings=["Выражение правила содержит свободные переменные; для sympy_expression это недопустимо."],
            confidence=None,
            details={"error": "rule_expression_symbols", "symbols": sorted(map(str, computed.free_symbols))},
            rule_code=code,
            rule_type=rule_type,
        )
    computed_answer = _format_number(computed)

    expected_raw = _scalar_expected(rule)
    expected_text: str | None = None
    if expected_raw is not None:
        try:
            expected_expr = _parse_expected_number(expected_raw)
            expected_text = _format_number(expected_expr)
            if not _expressions_equivalent(expected_expr, computed, tolerance):
                warnings.append(
                    f"Значение, вычисленное SymPy ({computed_answer}), расходится с expected правила ({expected_text})."
                )
        except ExpressionError as exc:
            warnings.append(f"Не удалось разобрать expected правила: {exc}")

    raw_answer = "" if answer is None else str(answer).strip()
    student: sympy.Expr
    try:
        student = parse_student_expression(raw_answer, variables=())
    except ExpressionError as exc:
        detail = f"Не удалось разобрать ответ ученика: {exc}"
        return RuleOutcome(
            confirmed=False,
            computed_answer=computed_answer,
            explanation=(
                f"Ответ «{_short(raw_answer)}» не распознан как число или математическое выражение. "
                f"Вычисленное значение: {computed_answer}."
            ),
            warnings=[detail],
            confidence=PROGRAMMATIC_CONFIDENCE,
            details={
                "rule_type": rule_type,
                "answer": _short(raw_answer, 200),
                "computed": computed_answer,
                "tolerance": tolerance,
                "parse_error": str(exc),
            },
            rule_code=code,
            rule_type=rule_type,
        )
    if student.free_symbols:
        return RuleOutcome(
            confirmed=False,
            computed_answer=computed_answer,
            explanation=(
                f"Ответ содержит переменные ({', '.join(sorted(map(str, student.free_symbols)))}), "
                f"а требуется числовое значение {computed_answer}."
            ),
            warnings=["Ответ содержит переменные; ожидается число или числовое выражение."],
            confidence=PROGRAMMATIC_CONFIDENCE,
            details={
                "rule_type": rule_type,
                "answer": _short(raw_answer, 200),
                "student_parsed": sympy.sstr(student),
                "computed": computed_answer,
                "tolerance": tolerance,
            },
            rule_code=code,
            rule_type=rule_type,
        )

    confirmed = _expressions_equivalent(student, computed, tolerance)
    if confirmed:
        explanation = (
            f"Значение выражения равно {computed_answer}. "
            f"Ответ ученика «{_short(raw_answer)}» эквивалентен вычисленному значению."
        )
    else:
        explanation = (
            f"Ответ ученика «{_short(raw_answer)}» не совпадает с вычисленным значением {computed_answer}."
        )
    details = {
        "rule_type": rule_type,
        "answer": _short(raw_answer, 200),
        "student_parsed": sympy.sstr(student),
        "computed": computed_answer,
        "expected": expected_text,
        "tolerance": tolerance,
    }
    return RuleOutcome(
        confirmed=confirmed,
        computed_answer=computed_answer,
        explanation=explanation,
        warnings=warnings,
        confidence=PROGRAMMATIC_CONFIDENCE,
        details=details,
        rule_code=code,
        rule_type=rule_type,
    )


# ---------------------------------------------------------------------------
# equation_roots
# ---------------------------------------------------------------------------


def _strip_root_prefix(part: str, variable: str) -> str:
    cleaned = _ROOT_PREFIX_RE.sub("", part.strip(), count=1)
    return cleaned.strip()


def parse_root_set(
    text: Any,
    *,
    variable: str = "x",
    expected_count: int | None = None,
    allow_comma: bool = True,
) -> list[list[sympy.Expr]]:
    """Разобрать набор корней ученика; вернуть варианты трактовки.

    Поддерживаются ``2;3``, ``2; 3``, ``2, 3``, ``-1; 2``, ``x=2; x=3``,
    ``{2; 3}``. Одиночная запятая без пробела («2,5») неоднозначна: при
    ``expected_count != 1`` возвращаются обе трактовки — десятичная дробь и
    два корня. Каждый корень разбирается тем же безопасным парсером.
    """
    raw = _clean_input(text)
    if not raw:
        raise ExpressionError("Пустой ответ: корни не указаны.")
    if raw.endswith(".") and ";" not in raw and "," not in raw:
        raw = raw[:-1].rstrip()
    if len(raw) >= 2 and (raw[0], raw[-1]) in {("{", "}"), ("[", "]")}:
        raw = raw[1:-1].strip()
    if not raw:
        raise ExpressionError("Пустой ответ: корни не указаны.")

    alternatives: list[list[str]] = []
    if ";" in raw:
        alternatives.append([part.strip() for part in raw.split(";")])
    elif "," in raw:
        if not allow_comma:
            # Запятая — десятичный разделитель («2,3» = 2.3), а не разделитель
            # корней; для заданий, требующих «;», трактуем строку как один корень.
            alternatives.append([raw])
        else:
            comma_split = bool(re.search(r",\s", raw)) or raw.count(",") >= 2
            if comma_split:
                alternatives.append([part.strip() for part in raw.split(",")])
            elif expected_count == 1:
                alternatives.append([raw])
            else:
                alternatives.append([raw])
                alternatives.append([part.strip() for part in raw.split(",")])
    else:
        alternatives.append([raw])

    parsed_alternatives: list[list[sympy.Expr]] = []
    for parts in alternatives:
        if any(not part for part in parts):
            continue
        roots: list[sympy.Expr] = []
        ok = True
        for part in parts:
            cleaned = _strip_root_prefix(part, variable)
            if not cleaned:
                ok = False
                break
            try:
                expr = parse_student_expression(cleaned, variables=())
            except ExpressionError:
                ok = False
                break
            if expr.free_symbols:
                ok = False
                break
            roots.append(expr)
        if ok and roots:
            parsed_alternatives.append(roots)
    if not parsed_alternatives:
        raise ExpressionError(
            "Не удалось разобрать корни. Ожидается формат «2; 3» (корни через точку с запятой)."
        )
    if expected_count is not None and expected_count > 0:
        # Точное совпадение по количеству — первым, затем остальные.
        parsed_alternatives.sort(key=lambda roots: 0 if len(roots) == expected_count else 1)
    return parsed_alternatives


def _parse_root_constraints(config: dict[str, Any], variable: str) -> list[dict[str, Any]]:
    """Ограничения на корни: ``constraints: ["x > 5"]`` или ``[{"op": ">", "value": 5}]``."""
    raw = config.get("constraints") or []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    if not isinstance(raw, list):
        raise ExpressionError("constraints должен быть списком.")
    parsed: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            match = re.match(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*(>=|<=|>|<)\s*(.+?)\s*$", item)
            if not match:
                raise ExpressionError(f"Не удалось разобрать условие «{_short(item, 40)}».")
            name, op, rhs_text = match.group(1), match.group(2), match.group(3)
            rhs = _parse_rule_expression(rhs_text, variables=())
            if rhs.free_symbols:
                raise ExpressionError("Правая часть условия не должна содержать переменных.")
            parsed.append({"name": name, "op": op, "value": rhs, "text": item.strip()})
        elif isinstance(item, dict):
            op = str(item.get("op", "")).strip()
            if op not in {">", ">=", "<", "<="}:
                raise ExpressionError("Недопустимая операция в constraints.")
            value_raw = item.get("value")
            if value_raw is None:
                raise ExpressionError("В constraints отсутствует value.")
            value = _parse_expected_number(value_raw)
            if value.free_symbols:
                raise ExpressionError("Значение constraints не должно содержать переменных.")
            name = str(item.get("variable") or variable)
            parsed.append(
                {"name": name, "op": op, "value": value, "text": f"{name} {op} {_format_number(value)}"}
            )
        else:
            raise ExpressionError("Недопустимый элемент constraints.")
    return parsed


def _root_satisfies(root: sympy.Expr, constraint: dict[str, Any], tolerance: float = 1e-9) -> bool:
    difference = root - constraint["value"]
    numeric = _complex_value(difference)
    if numeric is None or abs(numeric.imag) > 1e-9:
        return False
    value = numeric.real
    op = constraint["op"]
    eps = max(tolerance, 1e-12)
    if op == ">":
        return value > eps
    if op == ">=":
        return value >= -eps
    if op == "<":
        return value < -eps
    if op == "<=":
        return value <= eps
    return False


def _root_satisfies_all(root: sympy.Expr, constraints: Sequence[dict[str, Any]], tolerance: float) -> bool:
    return all(_root_satisfies(root, item, tolerance) for item in constraints)


def _substitution_ok(expression: sympy.Expr, variable: sympy.Symbol, root: sympy.Expr, tolerance: float) -> tuple[bool, str]:
    """Подставить корень в исходное выражение и проверить, что получается ноль."""
    try:
        substituted = expression.subs(variable, root)
        if substituted.has(sympy.zoo, sympy.nan, sympy.oo, -sympy.oo):
            return False, "подстановка не определена (деление на ноль или разрыв)"
        if substituted.free_symbols:
            return False, "после подстановки остались переменные"
        numeric = _complex_value(substituted)
        if numeric is None:
            simplified = sympy.simplify(substituted)
            numeric = _complex_value(simplified)
            if numeric is None:
                return False, "значение не является числом"
            substituted = simplified
        ok = abs(numeric) <= max(tolerance, 1e-9)
        rendered = _format_number(sympy.simplify(substituted))
        return ok, rendered
    except Exception as exc:  # noqa: BLE001
        return False, f"ошибка подстановки: {_short(exc, 60)}"


def _expected_roots_list(rule: Any) -> list[str] | None:
    expected = _expected(rule)
    if isinstance(expected, dict):
        if "roots" in expected and isinstance(expected["roots"], (list, tuple)):
            return [str(item) for item in expected["roots"]]
        if "value" in expected and isinstance(expected["value"], (list, tuple)):
            return [str(item) for item in expected["value"]]
        return None
    if isinstance(expected, (list, tuple)):
        return [str(item) for item in expected]
    return None


def _symbolic_multiplicities(expression: sympy.Expr, variable: sympy.Symbol) -> dict[str, int]:
    """Кратности корней многочлена (для рациональных уравнений — пусто)."""
    try:
        roots_with_mult = sympy.roots(expression, variable)
        return {_format_number(root): int(mult) for root, mult in roots_with_mult.items()}
    except Exception:  # noqa: BLE001
        return {}


def check_equation_roots(rule: Any, answer: Any) -> RuleOutcome:
    """Проверить набор корней уравнения: подстановка, полнота, порядок, ОДЗ."""
    code, rule_type = _rule_code(rule), "equation_roots"
    config = _config(rule)
    tolerance = _tolerance(config.get("tolerance"), 1e-9)
    domain = str(config.get("domain") or "real").strip().lower()
    requires_all = bool(config.get("requires_all_roots", True))
    require_ascending = bool(config.get("require_ascending", False))
    allow_duplicates = bool(config.get("allow_duplicates", True))
    allow_comma = bool(config.get("allow_comma_separator", True))
    variable_name = str(_get(rule, "variable") or "x").strip() or "x"
    variable = sympy.Symbol(variable_name)
    warnings: list[str] = []

    try:
        expression = _evaluate_rule_expression(rule, variables={variable_name}, allow_equation=True)
    except ExpressionError as exc:
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка недоступна: уравнение правила некорректно.",
            warnings=[f"Правило {code or rule_type}: {exc}"],
            details={"error": "rule_expression", "message": str(exc)},
            rule_code=code,
            rule_type=rule_type,
        )
    extra_symbols = expression.free_symbols - {variable}
    if extra_symbols:
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка недоступна: уравнение содержит лишние переменные.",
            warnings=["Уравнение правила содержит переменные, отличные от variable."],
            details={"error": "extra_symbols", "symbols": sorted(map(str, extra_symbols))},
            rule_code=code,
            rule_type=rule_type,
        )
    if expression == 0:
        return RuleOutcome(
            confirmed=None,
            explanation="Уравнение тождественно (0 = 0); проверка набора корней невозможна.",
            warnings=["Уравнение правила тождественно; задайте конкретное уравнение."],
            details={"error": "identity"},
            rule_code=code,
            rule_type=rule_type,
        )

    # Защита от слишком высокой степени (SymPy может считать очень долго).
    try:
        degree = sympy.Poly(expression, variable).degree()
        if degree > 8:
            return RuleOutcome(
                confirmed=None,
                explanation="Программная проверка недоступна: слишком высокая степень уравнения.",
                warnings=["Степень уравнения больше 8; автоматическое решение не выполняется."],
                details={"error": "degree_too_high", "degree": int(degree)},
                rule_code=code,
                rule_type=rule_type,
            )
    except Exception:  # noqa: BLE001 - не многочлен (например, рациональное уравнение)
        degree = None

    try:
        constraints = _parse_root_constraints(config, variable_name)
    except ExpressionError as exc:
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка недоступна: некорректные ограничения на корни.",
            warnings=[f"Правило {code or rule_type}: {exc}"],
            details={"error": "constraints", "message": str(exc)},
            rule_code=code,
            rule_type=rule_type,
        )

    # --- Решаем уравнение через SymPy ---------------------------------------
    try:
        raw_solutions = sympy.solve(expression, variable)
    except (NotImplementedError, ValueError, TypeError) as exc:
        return RuleOutcome(
            confirmed=None,
            explanation="SymPy не смог решить уравнение автоматически.",
            warnings=[f"SymPy не смог решить уравнение: {_short(exc, 80)}"],
            details={"error": "solve_failed", "message": _short(exc, 200)},
            rule_code=code,
            rule_type=rule_type,
        )
    if isinstance(raw_solutions, dict):
        raw_solutions = list(raw_solutions.values())
    if not isinstance(raw_solutions, (list, tuple, set)):
        raw_solutions = [raw_solutions]

    solved: list[sympy.Expr] = []
    unresolved: list[str] = []
    for solution in raw_solutions:
        if isinstance(solution, dict):
            solution = solution.get(variable)
        if solution is None:
            continue
        try:
            candidate = sympy.sympify(solution)
        except Exception:  # noqa: BLE001
            unresolved.append(str(solution))
            continue
        if not isinstance(candidate, sympy.Expr) or candidate.free_symbols:
            unresolved.append(str(solution))
            continue
        if candidate.has(sympy.zoo, sympy.nan, sympy.oo, -sympy.oo):
            continue
        solved.append(candidate)
    if unresolved:
        return RuleOutcome(
            confirmed=None,
            explanation="SymPy вернул решение в неразрешённом виде; нужна ручная проверка.",
            warnings=["Не все корни удалось вычислить в явном виде."],
            details={"error": "unresolved_solutions", "unresolved": unresolved[:5]},
            rule_code=code,
            rule_type=rule_type,
        )

    if domain == "real":
        real_roots = [root for root in solved if _is_real_value(root)]
    else:
        real_roots = list(solved)
    real_roots = _dedupe_roots(real_roots, tolerance)

    valid_expected: list[sympy.Expr] = []
    excluded_by_constraints: list[sympy.Expr] = []
    invalid_expected: list[sympy.Expr] = []
    for root in real_roots:
        substitution_ok, _ = _substitution_ok(expression, variable, root, tolerance)
        if not substitution_ok:
            invalid_expected.append(root)
            continue
        if not _root_satisfies_all(root, constraints, tolerance):
            excluded_by_constraints.append(root)
            continue
        valid_expected.append(root)
    valid_expected = _sort_roots(_dedupe_roots(valid_expected, tolerance))
    computed_answer = "; ".join(_format_number(root) for root in valid_expected)

    details: dict[str, Any] = {
        "rule_type": rule_type,
        "equation": str(_get(rule, "expression") or ""),
        "variable": variable_name,
        "domain": domain,
        "degree": int(degree) if degree is not None else None,
        "solved_roots": [_format_number(root) for root in _sort_roots(real_roots)],
        "expected_roots": [_format_number(root) for root in valid_expected],
        "excluded_by_constraints": [_format_number(root) for root in excluded_by_constraints],
        "invalid_roots": [_format_number(root) for root in invalid_expected],
        "constraints": [item["text"] for item in constraints],
        "multiplicities": _symbolic_multiplicities(expression, variable),
        "requires_all_roots": requires_all,
        "require_ascending": require_ascending,
        "tolerance": tolerance,
    }

    if not valid_expected:
        return RuleOutcome(
            confirmed=None,
            computed_answer=None,
            explanation="Уравнение не имеет допустимых действительных корней; автоматическая проверка не выполнена.",
            warnings=["SymPy не нашёл допустимых корней; пустой набор корней не проверяется автоматически."],
            details=details,
            rule_code=code,
            rule_type=rule_type,
        )

    # Сверка с expected (санити-чек автора правила, не меняет вердикт).
    declared_roots = _expected_roots_list(rule)
    if declared_roots is not None:
        try:
            declared_exprs = [_parse_expected_number(item) for item in declared_roots]
            declared_exprs = _sort_roots(_dedupe_roots(declared_exprs, tolerance))
            same = len(declared_exprs) == len(valid_expected) and all(
                _expressions_equivalent(a, b, tolerance) for a, b in zip(declared_exprs, valid_expected)
            )
            details["expected_declared"] = [_format_number(root) for root in declared_exprs]
            details["expected_matches"] = same
            if not same:
                warnings.append(
                    "Корни, вычисленные SymPy ("
                    + computed_answer
                    + "), расходятся с expected правила ("
                    + "; ".join(_format_number(root) for root in declared_exprs)
                    + ")."
                )
        except ExpressionError as exc:
            warnings.append(f"Не удалось разобрать expected.roots: {exc}")

    # --- Разбор ответа ученика ----------------------------------------------
    raw_answer = "" if answer is None else str(answer).strip()
    try:
        alternatives = parse_root_set(
            raw_answer,
            variable=variable_name,
            expected_count=len(valid_expected),
            allow_comma=allow_comma,
        )
    except ExpressionError as exc:
        expected_format = "; ".join(_format_number(root) for root in valid_expected)
        return RuleOutcome(
            confirmed=False,
            computed_answer=computed_answer,
            explanation=(
                f"Ответ «{_short(raw_answer)}» не распознан как набор корней. "
                f"Ожидаемый формат: «{expected_format}» (корни через точку с запятой)."
            ),
            warnings=[f"Не удалось разобрать ответ ученика: {exc}"],
            confidence=PROGRAMMATIC_CONFIDENCE,
            details={**details, "parse_error": str(exc), "answer": _short(raw_answer, 200)},
            rule_code=code,
            rule_type=rule_type,
        )

    def _evaluate_roots(student_raw: list[sympy.Expr]) -> dict[str, Any]:
        duplicates = len(student_raw) - len(_dedupe_roots(student_raw, tolerance))
        student_unique = _dedupe_roots(student_raw, tolerance)
        root_checks: list[dict[str, Any]] = []
        matched_student: list[sympy.Expr] = []
        for root in student_unique:
            substitution_ok, substituted_text = _substitution_ok(expression, variable, root, tolerance)
            constraint_ok = _root_satisfies_all(root, constraints, tolerance)
            matches_expected = any(_expressions_equivalent(root, expected, tolerance) for expected in valid_expected)
            root_checks.append(
                {
                    "root": _format_number(root),
                    "substitution_zero": substitution_ok,
                    "substitution_value": substituted_text,
                    "constraints_ok": constraint_ok,
                    "matches_expected": matches_expected,
                    "accepted": substitution_ok
                    and constraint_ok
                    and (matches_expected or not requires_all),
                }
            )
            if substitution_ok and constraint_ok and (matches_expected or not requires_all):
                matched_student.append(root)
        missing = [
            expected
            for expected in valid_expected
            if not any(_expressions_equivalent(expected, root, tolerance) for root in student_unique)
        ]
        extra = [
            root
            for root in student_unique
            if not any(_expressions_equivalent(root, expected, tolerance) for expected in valid_expected)
        ]
        if requires_all:
            missing_for_validity = missing
            extra_for_validity = [_format_number(root) for root in extra]
        else:
            # requires_all_roots=false: достаточно, чтобы каждый указанный корень
            # был решением; пропущенные корни не штрафуются, но неверные — да.
            missing_for_validity = []
            extra_for_validity = [
                item["root"]
                for item in root_checks
                if not (item["substitution_zero"] and item["constraints_ok"])
            ]
        roots_valid = (
            not missing_for_validity
            and not extra_for_validity
            and all(item["accepted"] for item in root_checks)
        )
        ascending = _is_ascending(student_unique, tolerance) if len(student_unique) > 1 else True
        # Дубликаты недопустимы и для одно-корневого уравнения («25;25»), если
        # правило явно не разрешает повторы.
        duplicates_ok = duplicates == 0 or allow_duplicates
        format_ok = (ascending or not require_ascending) and duplicates_ok
        local_warnings: list[str] = []
        if missing and requires_all:
            local_warnings.append("Не найден корень: " + ", ".join(_format_number(root) for root in missing) + ".")
        for item in root_checks:
            if item["accepted"]:
                continue
            root = item["root"]
            if not item["substitution_zero"]:
                local_warnings.append(
                    f"Корень {root} не является решением уравнения: подстановка даёт {item['substitution_value']}."
                )
            elif not item["constraints_ok"]:
                condition_text = ", ".join(
                    constraint["text"]
                    for constraint in constraints
                    if not _root_satisfies(sympy.sympify(root), constraint, tolerance)
                )
                local_warnings.append(f"Корень {root} не удовлетворяет условию: {condition_text}.")
            elif not item["matches_expected"] and requires_all:
                local_warnings.append(f"Лишний корень: {root}.")
        if require_ascending and not ascending and len(student_unique) > 1:
            local_warnings.append("Корни найдены верно, но нарушен требуемый порядок возрастания.")
        if duplicates and not allow_duplicates:
            local_warnings.append("Корень указан повторно, а по условию это недопустимо.")
        elif duplicates:
            local_warnings.append("Повторяющиеся корни учтены один раз.")
        return {
            "student_roots": [_format_number(root) for root in student_unique],
            "student_raw_count": len(student_raw),
            "duplicates": duplicates,
            "missing": [_format_number(root) for root in missing],
            "extra": list(extra_for_validity),
            "root_checks": root_checks,
            "ascending": ascending,
            "format_ok": format_ok,
            "roots_valid": roots_valid,
            "confirmed": bool(roots_valid and format_ok),
            "local_warnings": local_warnings,
        }

    evaluated = [_evaluate_roots(alternative) for alternative in alternatives]
    chosen = next((item for item in evaluated if item["confirmed"]), None)
    if chosen is None:
        chosen = evaluated[0]
    warnings.extend(chosen["local_warnings"])
    confirmed = bool(chosen["confirmed"])
    details.update(
        {
            "answer": _short(raw_answer, 200),
            "student_roots": chosen["student_roots"],
            "missing": chosen["missing"],
            "extra": chosen["extra"],
            "root_checks": chosen["root_checks"],
            "ascending": chosen["ascending"],
            "format_ok": chosen["format_ok"],
            "roots_valid": chosen["roots_valid"],
            "duplicates": chosen["duplicates"],
        }
    )

    if confirmed:
        parts = [f"Корни уравнения: {computed_answer}."]
        if excluded_by_constraints:
            parts.append(
                "Корни "
                + ", ".join(_format_number(root) for root in excluded_by_constraints)
                + " исключены условиями ("
                + ", ".join(item["text"] for item in constraints)
                + ")."
            )
        parts.append(
            "Каждый корень из ответа ученика подставлен в уравнение и обращает его в ноль; "
            "все допустимые корни найдены."
        )
        explanation = " ".join(parts)
    else:
        expected_format = "; ".join(_format_number(root) for root in valid_expected)
        explanation = (
            f"Ответ «{_short(raw_answer)}» не подтверждён. "
            + " ".join(warnings)
            + f" Ожидаемые корни: {expected_format}."
        ).strip()
    return RuleOutcome(
        confirmed=confirmed,
        computed_answer=computed_answer,
        explanation=explanation,
        warnings=warnings,
        confidence=PROGRAMMATIC_CONFIDENCE,
        details=details,
        rule_code=code,
        rule_type=rule_type,
    )


# ---------------------------------------------------------------------------
# symbolic_equivalence
# ---------------------------------------------------------------------------


def check_symbolic_equivalence(rule: Any, answer: Any) -> RuleOutcome:
    """Проверить тождественность выражения ученика эталонному выражению."""
    code, rule_type = _rule_code(rule), "symbolic_equivalence"
    config = _config(rule)
    tolerance = _tolerance(config.get("tolerance"), 1e-9)
    warnings: list[str] = []
    variables = {str(item) for item in (config.get("variables") or []) if str(item)}
    variable_field = _get(rule, "variable")
    if variable_field:
        variables.add(str(variable_field))
    if not variables:
        variables = {"x"}

    reference_raw = _get(rule, "expression")
    if not reference_raw:
        reference_raw = _scalar_expected(rule)
    if not reference_raw:
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка недоступна: в правиле не задано эталонное выражение.",
            warnings=["Для symbolic_equivalence нужен expression или expected.value."],
            details={"error": "no_reference"},
            rule_code=code,
            rule_type=rule_type,
        )
    try:
        reference = _parse_rule_expression(reference_raw, variables=variables)
    except ExpressionError as exc:
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка недоступна: эталонное выражение правила некорректно.",
            warnings=[f"Правило {code or rule_type}: {exc}"],
            details={"error": "rule_expression", "message": str(exc)},
            rule_code=code,
            rule_type=rule_type,
        )

    raw_answer = "" if answer is None else str(answer).strip()
    try:
        student = parse_student_expression(raw_answer, variables=variables)
    except ExpressionError as exc:
        return RuleOutcome(
            confirmed=False,
            computed_answer=sympy.sstr(reference),
            explanation=f"Ответ «{_short(raw_answer)}» не распознан как математическое выражение.",
            warnings=[f"Не удалось разобрать ответ ученика: {exc}"],
            confidence=PROGRAMMATIC_CONFIDENCE,
            details={"rule_type": rule_type, "answer": _short(raw_answer, 200), "parse_error": str(exc)},
            rule_code=code,
            rule_type=rule_type,
        )

    allowed_forms_raw = config.get("allowed_forms")
    expected = _expected(rule)
    if allowed_forms_raw is None and isinstance(expected, dict):
        allowed_forms_raw = expected.get("allowed_forms")
    allowed_forms: list[str] = []
    if isinstance(allowed_forms_raw, (list, tuple)):
        allowed_forms = [str(item) for item in allowed_forms_raw]
    elif isinstance(allowed_forms_raw, str):
        allowed_forms = [allowed_forms_raw]

    confirmed = _expressions_equivalent(student, reference, tolerance)
    accepted_form: str | None = None
    if not confirmed:
        for form in allowed_forms:
            try:
                form_expr = _parse_rule_expression(form, variables=variables)
            except ExpressionError:
                warnings.append(f"Некорректная форма в allowed_forms: «{_short(form, 40)}».")
                continue
            if _expressions_equivalent(student, form_expr, tolerance):
                confirmed = True
                accepted_form = form
                break

    reference_text = sympy.sstr(reference)
    if confirmed:
        if accepted_form is not None:
            explanation = (
                f"Ответ ученика «{_short(raw_answer)}» тождественно равен допустимой форме "
                f"«{_short(accepted_form)}» (эталон: {reference_text})."
            )
        else:
            explanation = (
                f"Ответ ученика «{_short(raw_answer)}» тождественно равен эталонному выражению {reference_text}."
            )
    else:
        explanation = (
            f"Ответ ученика «{_short(raw_answer)}» не тождественен эталонному выражению {reference_text}."
        )
    details = {
        "rule_type": rule_type,
        "answer": _short(raw_answer, 200),
        "student_parsed": sympy.sstr(student),
        "reference": reference_text,
        "allowed_forms": allowed_forms,
        "accepted_form": accepted_form,
        "variables": sorted(variables),
    }
    return RuleOutcome(
        confirmed=confirmed,
        computed_answer=reference_text,
        explanation=explanation,
        warnings=warnings,
        confidence=PROGRAMMATIC_CONFIDENCE,
        details=details,
        rule_code=code,
        rule_type=rule_type,
    )


# ---------------------------------------------------------------------------
# numeric_tolerance
# ---------------------------------------------------------------------------


def check_numeric_tolerance(rule: Any, answer: Any) -> RuleOutcome:
    """Сравнить числовой ответ ученика с expected/expression в пределах допуска."""
    code, rule_type = _rule_code(rule), "numeric_tolerance"
    config = _config(rule)
    warnings: list[str] = []
    tolerance = _tolerance(
        config.get("tolerance", _expected_tolerance(rule)),
        1e-6,
    )

    computed_expr: sympy.Expr | None = None
    if _get(rule, "expression"):
        try:
            computed_expr = _evaluate_rule_expression(rule, variables=())
        except ExpressionError as exc:
            warnings.append(f"Не удалось вычислить expression правила: {exc}")
        if computed_expr is not None and computed_expr.free_symbols:
            warnings.append("Выражение правила содержит переменные и не может быть вычислено.")
            computed_expr = None

    expected_raw = _scalar_expected(rule)
    target: sympy.Expr | None = None
    if expected_raw is not None:
        try:
            target = _parse_expected_number(expected_raw)
        except ExpressionError as exc:
            warnings.append(f"Не удалось разобрать expected правила: {exc}")
    if computed_expr is not None and target is not None:
        if not _expressions_equivalent(computed_expr, target, tolerance):
            warnings.append(
                f"Значение expression ({_format_number(computed_expr)}) расходится с expected ({_format_number(target)})."
            )
    elif computed_expr is not None:
        target = computed_expr
    if target is None:
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка недоступна: в правиле нет ни expression, ни expected.",
            warnings=["Для numeric_tolerance нужен expression или expected.value."],
            details={"error": "no_target", "rule_warnings": warnings},
            rule_code=code,
            rule_type=rule_type,
        )
    if target.free_symbols:
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка недоступна: целевое значение содержит переменные.",
            warnings=["Целевое значение numeric_tolerance содержит переменные."],
            details={"error": "target_symbols"},
            rule_code=code,
            rule_type=rule_type,
        )
    target_value = _complex_value(target)
    if target_value is None or abs(target_value.imag) > 1e-9:
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка недоступна: целевое значение не является действительным числом.",
            warnings=["Целевое значение numeric_tolerance не является действительным числом."],
            details={"error": "target_not_real"},
            rule_code=code,
            rule_type=rule_type,
        )
    computed_answer = _format_number(_sort_target(target))

    raw_answer = "" if answer is None else str(answer).strip()
    try:
        student = parse_student_expression(raw_answer, variables=())
    except ExpressionError as exc:
        return RuleOutcome(
            confirmed=False,
            computed_answer=computed_answer,
            explanation=(
                f"Ответ «{_short(raw_answer)}» не распознан как число. Ожидаемое значение: {computed_answer}."
            ),
            warnings=[f"Не удалось разобрать ответ ученика: {exc}"],
            confidence=PROGRAMMATIC_CONFIDENCE,
            details={"rule_type": rule_type, "answer": _short(raw_answer, 200), "parse_error": str(exc)},
            rule_code=code,
            rule_type=rule_type,
        )
    if student.free_symbols:
        return RuleOutcome(
            confirmed=False,
            computed_answer=computed_answer,
            explanation="Ответ содержит переменные, а ожидается число.",
            warnings=["Ответ содержит переменные; ожидается числовое значение."],
            confidence=PROGRAMMATIC_CONFIDENCE,
            details={"rule_type": rule_type, "answer": _short(raw_answer, 200)},
            rule_code=code,
            rule_type=rule_type,
        )
    difference = _complex_value(student - target)
    difference_abs = abs(difference) if difference is not None else None
    confirmed = difference_abs is not None and difference_abs <= tolerance + 1e-12
    student_value = _format_number(student)
    if confirmed:
        explanation = (
            f"Числовое значение ответа «{_short(raw_answer)}» равно {student_value} и совпадает "
            f"с ожидаемым {computed_answer} в пределах допуска {tolerance:g}."
        )
    else:
        explanation = (
            f"Числовое значение ответа «{_short(raw_answer)}» ({student_value}) отличается от ожидаемого "
            f"{computed_answer} больше чем на допуск {tolerance:g}."
        )
    details = {
        "rule_type": rule_type,
        "answer": _short(raw_answer, 200),
        "student_value": student_value,
        "expected": computed_answer,
        "tolerance": tolerance,
        "difference": difference_abs,
    }
    return RuleOutcome(
        confirmed=confirmed,
        computed_answer=computed_answer,
        explanation=explanation,
        warnings=warnings,
        confidence=PROGRAMMATIC_CONFIDENCE,
        details=details,
        rule_code=code,
        rule_type=rule_type,
    )


def _sort_target(expr: sympy.Expr) -> sympy.Expr:
    try:
        return sympy.simplify(expr)
    except Exception:  # noqa: BLE001
        return expr


# ---------------------------------------------------------------------------
# domain_check
# ---------------------------------------------------------------------------

_DOMAIN_KEYS = {
    "positive",
    "non_negative",
    "integer",
    "not_zero",
    "min",
    "max",
    "min_exclusive",
    "max_exclusive",
    "allowed_values",
    "forbidden_values",
}


def check_domain_check(rule: Any, answer: Any) -> RuleOutcome:
    """Проверить, что числовой ответ удовлетворяет ограничениям (ОДЗ/диапазон)."""
    code, rule_type = _rule_code(rule), "domain_check"
    config = _config(rule)
    expected = _expected(rule)
    merged: dict[str, Any] = {}
    if isinstance(expected, dict):
        merged.update({key: value for key, value in expected.items() if key in _DOMAIN_KEYS})
    merged.update({key: value for key, value in config.items() if key in _DOMAIN_KEYS})
    warnings: list[str] = []

    raw_answer = "" if answer is None else str(answer).strip()
    try:
        student = parse_student_expression(raw_answer, variables=())
    except ExpressionError as exc:
        return RuleOutcome(
            confirmed=False,
            explanation=f"Ответ «{_short(raw_answer)}» не распознан как число; ограничения проверить нельзя.",
            warnings=[f"Не удалось разобрать ответ ученика: {exc}"],
            confidence=PROGRAMMATIC_CONFIDENCE,
            details={"rule_type": rule_type, "answer": _short(raw_answer, 200), "parse_error": str(exc)},
            rule_code=code,
            rule_type=rule_type,
        )
    if student.free_symbols:
        return RuleOutcome(
            confirmed=False,
            explanation="Ответ содержит переменные; проверка числовых ограничений невозможна.",
            warnings=["Ответ содержит переменные; ожидается число."],
            confidence=PROGRAMMATIC_CONFIDENCE,
            details={"rule_type": rule_type, "answer": _short(raw_answer, 200)},
            rule_code=code,
            rule_type=rule_type,
        )
    numeric = _complex_value(student)
    if numeric is None or abs(numeric.imag) > 1e-9:
        return RuleOutcome(
            confirmed=False,
            explanation="Ответ не является действительным числом; ограничения не выполнены.",
            warnings=["Ответ не является действительным числом."],
            confidence=PROGRAMMATIC_CONFIDENCE,
            details={"rule_type": rule_type, "answer": _short(raw_answer, 200)},
            rule_code=code,
            rule_type=rule_type,
        )
    value = numeric.real
    tolerance = _tolerance(config.get("tolerance", 1e-9), 1e-9)
    checks: list[dict[str, Any]] = []

    def _add(text: str, ok: bool) -> None:
        checks.append({"check": text, "ok": bool(ok)})

    if merged.get("positive") is True:
        _add("значение должно быть положительным", value > tolerance)
    if merged.get("non_negative") is True:
        _add("значение должно быть неотрицательным", value >= -tolerance)
    if merged.get("not_zero") is True:
        _add("значение не должно быть равно нулю", abs(value) > tolerance)
    if merged.get("integer") is True:
        _add("значение должно быть целым", abs(value - round(value)) <= tolerance)

    def _limit(key: str) -> float | None:
        if key not in merged or merged[key] is None:
            return None
        try:
            parsed = _parse_expected_number(merged[key])
            numeric_limit = _complex_value(parsed)
            if numeric_limit is None or abs(numeric_limit.imag) > 1e-9:
                raise ExpressionError("не число")
            return numeric_limit.real
        except ExpressionError as exc:
            warnings.append(f"Некорректное ограничение {key}: {exc}")
            return None

    minimum = _limit("min")
    maximum = _limit("max")
    min_exclusive = _limit("min_exclusive")
    max_exclusive = _limit("max_exclusive")
    if minimum is not None:
        _add(f"значение должно быть не меньше {_format_number(sympy.Float(minimum))}", value >= minimum - tolerance)
    if maximum is not None:
        _add(f"значение должно быть не больше {_format_number(sympy.Float(maximum))}", value <= maximum + tolerance)
    if min_exclusive is not None:
        _add(f"значение должно быть больше {_format_number(sympy.Float(min_exclusive))}", value > min_exclusive + tolerance)
    if max_exclusive is not None:
        _add(f"значение должно быть меньше {_format_number(sympy.Float(max_exclusive))}", value < max_exclusive - tolerance)

    for key, should_contain in (("allowed_values", True), ("forbidden_values", False)):
        raw_values = merged.get(key)
        if raw_values is None:
            continue
        if not isinstance(raw_values, (list, tuple, set)):
            raw_values = [raw_values]
        allowed_numbers: list[float] = []
        for item in raw_values:
            try:
                parsed = _parse_expected_number(item)
                numeric_item = _complex_value(parsed)
                if numeric_item is not None and abs(numeric_item.imag) <= 1e-9:
                    allowed_numbers.append(numeric_item.real)
            except ExpressionError:
                warnings.append(f"Некорректное значение в {key}: {_short(item, 30)}")
        in_values = any(abs(value - allowed) <= tolerance for allowed in allowed_numbers)
        if should_contain:
            _add(
                "значение должно входить в допустимый набор: "
                + ", ".join(_format_number(sympy.Float(item)) for item in allowed_numbers),
                in_values,
            )
        else:
            _add(
                "значение не должно входить в запрещённый набор: "
                + ", ".join(_format_number(sympy.Float(item)) for item in allowed_numbers),
                not in_values,
            )

    if not checks:
        return RuleOutcome(
            confirmed=None,
            explanation="Правило domain_check не содержит ограничений; проверять нечего.",
            warnings=["Для domain_check не заданы ограничения."],
            details={"error": "no_constraints", "rule_warnings": warnings},
            rule_code=code,
            rule_type=rule_type,
        )
    failed = [item["check"] for item in checks if not item["ok"]]
    confirmed = not failed
    student_text = _format_number(student)
    if confirmed:
        explanation = (
            f"Значение {student_text} удовлетворяет ограничениям: "
            + "; ".join(item["check"] for item in checks)
            + "."
        )
    else:
        explanation = f"Значение {student_text} не удовлетворяет ограничениям: " + "; ".join(failed) + "."
    details = {
        "rule_type": rule_type,
        "answer": _short(raw_answer, 200),
        "student_value": student_text,
        "checks": checks,
        "failed": failed,
        "tolerance": tolerance,
    }
    return RuleOutcome(
        confirmed=confirmed,
        computed_answer=None,
        explanation=explanation,
        warnings=warnings,
        confidence=PROGRAMMATIC_CONFIDENCE,
        details=details,
        rule_code=code,
        rule_type=rule_type,
    )


# ---------------------------------------------------------------------------
# criteria_check
# ---------------------------------------------------------------------------


def _normalize_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value if value is not None else "").strip().casefold().replace("ё", "е"))


def _normalize_criteria(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        if isinstance(raw.get("criteria"), list):
            raw = raw["criteria"]
        elif isinstance(raw.get("items"), list):
            raw = raw["items"]
        else:
            raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    items: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            items.append(dict(item))
        elif isinstance(item, str):
            items.append({"type": "contains", "expected": item, "required": True})
    return items


def check_criteria_check(
    rule: Any,
    answer: Any,
    *,
    reference_answer: str | None = None,
    context: dict[str, Any] | None = None,
) -> RuleOutcome:
    """Проверить структурированные критерии. Ручные критерии → ``confirmed=None``."""
    code, rule_type = _rule_code(rule), "criteria_check"
    config = _config(rule)
    expected = _expected(rule)
    warnings: list[str] = []
    criteria = _normalize_criteria(config.get("criteria"))
    if not criteria:
        criteria = _normalize_criteria(expected)
    if not criteria:
        return RuleOutcome(
            confirmed=None,
            explanation="Правило criteria_check не содержит критериев; проверка не выполнена.",
            warnings=["Для criteria_check не заданы критерии."],
            details={"error": "no_criteria"},
            rule_code=code,
            rule_type=rule_type,
        )

    text = "" if answer is None else str(answer).strip()
    normalized_answer = _normalize_text(text)
    results: list[dict[str, Any]] = []
    any_required_failed = False
    any_required_manual = False
    tolerance = _tolerance(config.get("tolerance"), 1e-6)

    def _numeric_pair(left: Any, right: Any) -> tuple[float | None, float | None]:
        try:
            left_expr = parse_student_expression(str(left), variables=())
            right_expr = _parse_expected_number(right)
            left_value = _complex_value(left_expr)
            right_value = _complex_value(right_expr)
            if left_value is None or right_value is None:
                return None, None
            if abs(left_value.imag) > 1e-9 or abs(right_value.imag) > 1e-9:
                return None, None
            return left_value.real, right_value.real
        except ExpressionError:
            return None, None

    for index, criterion in enumerate(criteria):
        criterion_type = str(criterion.get("type") or "contains").strip().lower()
        required = bool(criterion.get("required", True))
        description = str(
            criterion.get("description") or criterion.get("code") or criterion.get("label") or f"Критерий {index + 1}"
        )
        expected_value = criterion.get("expected", criterion.get("value", criterion.get("pattern")))
        ok: bool | None
        note = ""
        if criterion_type in {"manual", "expert"}:
            ok, note = None, "требует проверки экспертом"
        elif criterion_type in {"equals", "exact", "answer"}:
            if expected_value is None:
                ok, note = None, "не задано expected"
            else:
                ok = normalized_answer == _normalize_text(expected_value)
                if not ok:
                    left_num, right_num = _numeric_pair(text, expected_value)
                    if left_num is not None and right_num is not None:
                        ok = abs(left_num - right_num) <= tolerance + 1e-12
                note = f"ожидается «{_short(expected_value, 60)}»"
        elif criterion_type == "contains":
            if expected_value is None:
                ok, note = None, "не задано expected"
            else:
                ok = _normalize_text(expected_value) in normalized_answer
                note = f"должно содержать «{_short(expected_value, 60)}»"
        elif criterion_type == "not_contains":
            if expected_value is None:
                ok, note = None, "не задано expected"
            else:
                ok = _normalize_text(expected_value) not in normalized_answer
                note = f"не должно содержать «{_short(expected_value, 60)}»"
        elif criterion_type == "regex":
            pattern = str(expected_value or "")
            if not pattern or len(pattern) > 300:
                ok, note = None, "некорректный regex"
            else:
                try:
                    ok = re.search(pattern, text, flags=re.IGNORECASE | re.UNICODE) is not None
                    note = f"шаблон /{_short(pattern, 60)}/"
                except re.error as exc:
                    ok, note = None, f"ошибка regex: {_short(exc, 40)}"
        elif criterion_type == "min_length":
            try:
                minimum_length = int(expected_value)
                ok = len(text.strip()) >= minimum_length
                note = f"длина не меньше {minimum_length}"
            except (TypeError, ValueError):
                ok, note = None, "некорректная min_length"
        elif criterion_type == "numeric":
            if expected_value is None:
                ok, note = None, "не задано expected"
            else:
                left_num, right_num = _numeric_pair(text, expected_value)
                ok = left_num is not None and right_num is not None and abs(left_num - right_num) <= tolerance + 1e-12
                note = f"число {_short(expected_value, 40)} ± {tolerance:g}"
        elif criterion_type in {"answer_correct", "correct"}:
            answer_is_correct = (context or {}).get("answer_is_correct")
            if answer_is_correct is None and reference_answer is not None:
                left_num, right_num = _numeric_pair(text, reference_answer)
                if left_num is not None and right_num is not None:
                    answer_is_correct = abs(left_num - right_num) <= tolerance + 1e-12
                else:
                    answer_is_correct = normalized_answer == _normalize_text(reference_answer)
            ok = None if answer_is_correct is None else bool(answer_is_correct)
            note = "вердикт по ответу"
        else:
            ok, note = None, f"неизвестный тип критерия «{criterion_type}»"
            warnings.append(f"Критерий «{_short(description, 50)}»: неизвестный тип «{criterion_type}».")
        if required and ok is False:
            any_required_failed = True
        if required and ok is None:
            any_required_manual = True
        results.append(
            {
                "index": index,
                "description": description,
                "type": criterion_type,
                "required": required,
                "ok": ok,
                "note": note,
            }
        )

    if any_required_failed:
        confirmed: bool | None = False
    elif any_required_manual:
        confirmed = None
    else:
        confirmed = True

    failed = [item["description"] for item in results if item["required"] and item["ok"] is False]
    manual = [item["description"] for item in results if item["required"] and item["ok"] is None]
    if confirmed is True:
        explanation = "Все автоматически проверяемые критерии выполнены: " + "; ".join(
            item["description"] for item in results
        )
    elif confirmed is False:
        explanation = "Не выполнены критерии: " + "; ".join(failed) + "."
    else:
        explanation = (
            "Часть критериев требует ручной проверки экспертом: " + "; ".join(manual) + "."
        )
    details = {
        "rule_type": rule_type,
        "criteria": criteria,
        "results": results,
        "failed": failed,
        "manual": manual,
        "answer": _short(text, 300),
    }
    return RuleOutcome(
        confirmed=confirmed,
        computed_answer=None,
        explanation=explanation,
        warnings=warnings,
        confidence=PROGRAMMATIC_CONFIDENCE if confirmed is not None else None,
        details=details,
        rule_code=code,
        rule_type=rule_type,
    )


# ---------------------------------------------------------------------------
# Диспетчер
# ---------------------------------------------------------------------------


def _dispatch(
    rule: Any,
    answer: Any,
    *,
    reference_answer: str | None,
    context: dict[str, Any] | None,
) -> RuleOutcome:
    rule_type = rule_type_of(rule)
    code = _rule_code(rule)
    if rule_type == "sympy_expression":
        return check_sympy_expression(rule, answer)
    if rule_type == "equation_roots":
        return check_equation_roots(rule, answer)
    if rule_type == "symbolic_equivalence":
        return check_symbolic_equivalence(rule, answer)
    if rule_type == "numeric_tolerance":
        return check_numeric_tolerance(rule, answer)
    if rule_type == "domain_check":
        return check_domain_check(rule, answer)
    if rule_type == "criteria_check":
        return check_criteria_check(rule, answer, reference_answer=reference_answer, context=context)
    return RuleOutcome(
        confirmed=None,
        explanation=f"Неизвестный тип правила: {rule_type!r}.",
        warnings=[f"Неизвестный тип правила {rule_type!r}; проверка пропущена."],
        details={"error": "unknown_rule_type", "rule_type": rule_type},
        rule_code=code,
        rule_type=rule_type,
    )


def check_rule(
    rule: Any,
    answer: Any,
    *,
    timeout_seconds: float | None = DEFAULT_RULE_TIMEOUT_SECONDS,
    reference_answer: str | None = None,
    context: dict[str, Any] | None = None,
) -> RuleOutcome:
    """Выполнить одно правило с таймаутом и полной изоляцией ошибок.

    Никогда не бросает исключений наружу: ошибка правила → ``confirmed=None``
    с предупреждением, чтобы основной сценарий проверки не падал.
    """
    rule_type = rule_type_of(rule)
    code = _rule_code(rule)
    started = time.perf_counter()
    timeout = DEFAULT_RULE_TIMEOUT_SECONDS if timeout_seconds is None else float(timeout_seconds)
    try:
        finished, outcome = run_with_timeout(
            lambda: _dispatch(rule, answer, reference_answer=reference_answer, context=context),
            timeout,
        )
    except Exception as exc:  # noqa: BLE001 - ошибки SymPy/правила не должны ломать поток
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка завершилась ошибкой; ответ не подтверждён программно.",
            warnings=[f"Ошибка программной проверки ({type(exc).__name__}): {_short(exc, 120)}"],
            details={"error": "exception", "exception": type(exc).__name__},
            rule_code=code,
            rule_type=rule_type,
        )
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    if not finished:
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка превысила лимит времени; требуется ручная проверка.",
            warnings=[f"Превышен лимит времени программной проверки ({timeout:g} с)."],
            details={"error": "timeout", "timeout_seconds": timeout, "elapsed_ms": elapsed_ms},
            rule_code=code,
            rule_type=rule_type,
        )
    if not isinstance(outcome, RuleOutcome):  # pragma: no cover - защита от расширений
        return RuleOutcome(
            confirmed=None,
            explanation="Программная проверка вернула неожиданный результат.",
            warnings=["Внутренняя ошибка: проверка вернула результат неверного типа."],
            details={"error": "bad_outcome"},
            rule_code=code,
            rule_type=rule_type,
        )
    outcome.rule_code = outcome.rule_code or code
    outcome.rule_type = outcome.rule_type or rule_type
    outcome.details.setdefault("elapsed_ms", elapsed_ms)
    return outcome
