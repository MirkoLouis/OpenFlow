"""Declarative gate interpreter: pure evaluation of gate conditions, no I/O."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from openflow.engine.definition import (
    COMPARISON_OPS,
    AggregateCondition,
    AllCondition,
    AnyCondition,
    FormFieldCondition,
    GateCondition,
    LeafCondition,
    NotCondition,
)
from openflow.engine.paths import parse_path

Submissions = Mapping[str, Sequence[Mapping[str, Any]]]

# Operator symbols shown in failure messages
OP_SYMBOLS = {"eq": "=", "ne": "≠", "gt": ">", "gte": "≥", "lt": "<", "lte": "≤", "in_": "in"}

# Aggregate labels shown in failure messages
AGG_LABELS = {"avg": "average", "min": "minimum", "max": "maximum", "count": "count"}


@dataclass(frozen=True)
class GateResult:
    """Outcome of a gate: whether it passed and the plain-English reasons it did not."""

    passed: bool
    failures: tuple[str, ...]


def evaluate_gate(condition: GateCondition | None, submissions: Submissions) -> GateResult:
    """Evaluate a gate against the submissions grouped by form key; no gate always passes."""
    if condition is None:
        return GateResult(passed=True, failures=())
    failures = _failures(condition, submissions)
    return GateResult(passed=not failures, failures=tuple(failures))


def extract_matches(data: Any, path: str) -> list[tuple[str, Any]]:
    """Resolve a dotted path against data; `*` expands over object values or array items."""
    matches: list[tuple[str, Any]] = [("", data)]
    # Walk one segment at a time, fanning out on wildcards
    for segment in parse_path(path):
        expanded: list[tuple[str, Any]] = []
        for prefix, node in matches:
            expanded.extend(_step(prefix, node, segment))
        matches = expanded
    return matches


def extract_values(data: Any, path: str) -> list[Any]:
    """Resolve a dotted path to the list of matched values."""
    return [value for _, value in extract_matches(data, path)]


def _step(prefix: str, node: Any, segment: str) -> list[tuple[str, Any]]:
    """Apply one path segment to one node, returning the child nodes with their locations."""
    # Wildcard over array items
    if segment == "*" and isinstance(node, list):
        items = cast("list[Any]", node)
        return [(_join(prefix, str(index)), item) for index, item in enumerate(items)]
    # Wildcard over object values
    if segment == "*" and isinstance(node, dict):
        children = cast("dict[Any, Any]", node)
        return [(_join(prefix, str(key)), item) for key, item in children.items()]
    # Plain key lookup on an object
    if isinstance(node, dict) and segment in node:
        return [(_join(prefix, segment), node[segment])]
    return []


def _join(prefix: str, segment: str) -> str:
    """Join a location prefix and a segment with a dot."""
    return f"{prefix}.{segment}" if prefix else segment


def _failures(condition: GateCondition, submissions: Submissions) -> list[str]:
    """Return the failure reasons of a condition; an empty list means it passed."""
    if isinstance(condition, AllCondition):
        # Every child must pass; report all failures
        return [reason for child in condition.all for reason in _failures(child, submissions)]
    if isinstance(condition, AnyCondition):
        return _any_failures(condition, submissions)
    if isinstance(condition, NotCondition):
        # The inner condition must fail for `not` to pass. A missing form makes the inner
        # condition fail, so `not` over it passes (intended: "absent" satisfies "not X")
        if _failures(condition.not_, submissions):
            return []
        return [f"not ({_describe(condition.not_)}): condition passed but must fail"]
    if isinstance(condition, AggregateCondition):
        return _aggregate_failures(condition, submissions)
    return _leaf_failures(condition, submissions)


def _any_failures(condition: AnyCondition, submissions: Submissions) -> list[str]:
    """`any` passes when one child passes; otherwise report every child's failures."""
    collected: list[str] = []
    for child in condition.any:
        child_failures = _failures(child, submissions)
        if not child_failures:
            return []
        collected.extend(child_failures)
    return collected or ["No alternatives given in 'any' condition"]


def _leaf_failures(condition: LeafCondition, submissions: Submissions) -> list[str]:
    """A leaf needs at least one matched value and every matched value must satisfy the op."""
    prepared = _prepare(condition, submissions)
    # No submissions for the form: nothing to evaluate
    if isinstance(prepared, str):
        return [prepared]
    form_submissions, op, expected = prepared
    matches = [
        match for data in form_submissions for match in extract_matches(data, condition.field)
    ]
    if not matches:
        return [f"{condition.form}: no value found for {condition.field}"]
    failures: list[str] = []
    # One reason per value that does not satisfy the operator
    for location, actual in matches:
        if _compare(op, actual, expected):
            continue
        failures.append(
            f"{condition.form}: {location} is {_show(actual)}, needs {_needs(op, expected)}"
            + _mismatch_note(op, actual, expected)
        )
    return failures


def _aggregate_failures(condition: AggregateCondition, submissions: Submissions) -> list[str]:
    """Compute the aggregate over the form's submissions, then compare it."""
    prepared = _prepare(condition, submissions)
    # No submissions for the form: nothing to evaluate
    if isinstance(prepared, str):
        return [prepared]
    form_submissions, op, expected = prepared
    label = f"{AGG_LABELS[condition.agg]} of {condition.field}"
    # count counts submissions, not matched values
    if condition.agg == "count":
        actual: float = len(form_submissions)
        shown = str(len(form_submissions))
    else:
        numbers = [
            value
            for data in form_submissions
            for value in extract_values(data, condition.field)
            if _is_number(value)
        ]
        if not numbers:
            return [f"{condition.form}: no numeric values in {condition.field} for {label}"]
        actual = _reduce(condition.agg, numbers)
        shown = _show_average(op, actual, expected) if condition.agg == "avg" else _show(actual)
    if _compare(op, actual, expected):
        return []
    return [
        f"{condition.form}: {label} is {shown}, needs {_needs(op, expected)}"
        + _mismatch_note(op, actual, expected)
    ]


def _prepare(
    condition: FormFieldCondition, submissions: Submissions
) -> tuple[Sequence[Mapping[str, Any]], str, Any] | str:
    """Shared preamble: the form's submissions, operator and operand, or the failure message."""
    form_submissions = submissions.get(condition.form)
    # An absent or empty form cannot satisfy anything
    if not form_submissions:
        return f"No submissions for form '{condition.form}'"
    op = _operator(condition)
    return form_submissions, op, getattr(condition, op)


def _show_average(op: str, actual: float, expected: Any) -> str:
    """Round an average for a failure message, widening until it still reads as a failure."""
    # One decimal is enough unless rounding would flip the verdict (3.46 vs >= 3.5)
    for digits in range(1, 7):
        shown = f"{actual:.{digits}f}"
        if not _compare(op, float(shown), expected):
            return shown
    return repr(actual)


def _reduce(kind: str, numbers: list[Any]) -> float:
    """Reduce numeric values with avg, min or max."""
    if kind == "avg":
        return sum(numbers) / len(numbers)
    if kind == "min":
        return min(numbers)
    return max(numbers)


def _operator(condition: FormFieldCondition) -> str:
    """Return the single operator set on a leaf or aggregate condition."""
    # model_fields_set keeps explicit None/falsy operands visible
    return next(op for op in COMPARISON_OPS if op in condition.model_fields_set)


def _is_number(value: Any) -> bool:
    """True for int and float values; bool is excluded."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _same(left: Any, right: Any) -> bool:
    """Equality that never equates a bool with a number."""
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return left == right


def _ordered(left: Any, right: Any) -> bool:
    """True when two values can be ordered: both numbers or both strings."""
    return (_is_number(left) and _is_number(right)) or (
        isinstance(left, str) and isinstance(right, str)
    )


def _compare(op: str, actual: Any, expected: Any) -> bool:
    """Apply an operator; incomparable types are false, never an exception."""
    if op == "eq":
        return _same(actual, expected)
    if op == "ne":
        return not _same(actual, expected)
    if op == "in_":
        return isinstance(expected, (list, tuple)) and any(
            _same(actual, item) for item in cast("Sequence[Any]", expected)
        )
    if not _ordered(actual, expected):
        return False
    if op == "gt":
        return actual > expected
    if op == "gte":
        return actual >= expected
    if op == "lt":
        return actual < expected
    return actual <= expected


def _mismatch_note(op: str, actual: Any, expected: Any) -> str:
    """Explain a failure caused by incomparable types."""
    if op in ("eq", "ne", "in_") or _ordered(actual, expected):
        return ""
    return " (values of different types cannot be compared)"


def _show(value: Any) -> str:
    """Render a value for a message: plain strings, JSON-like booleans and null."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_show(item) for item in cast("Sequence[Any]", value)) + "]"
    return str(value)


def _needs(op: str, expected: Any) -> str:
    """Render the requirement of an operator: bare value for eq, symbol plus value otherwise."""
    if op == "eq":
        return _show(expected)
    return f"{OP_SYMBOLS[op]} {_show(expected)}"


def _describe(condition: GateCondition) -> str:
    """Short readable description of a condition, used inside `not` messages."""
    if isinstance(condition, AllCondition):
        return " and ".join(_describe(child) for child in condition.all)
    if isinstance(condition, AnyCondition):
        return " or ".join(_describe(child) for child in condition.any)
    if isinstance(condition, NotCondition):
        return f"not ({_describe(condition.not_)})"
    op = _operator(condition)
    subject = condition.field
    if isinstance(condition, AggregateCondition):
        subject = f"{AGG_LABELS[condition.agg]} of {condition.field}"
    return f"{condition.form}: {subject} {OP_SYMBOLS[op]} {_show(getattr(condition, op))}"
