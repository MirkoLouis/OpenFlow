"""Gate interpreter: leaf, aggregate and composite semantics, failure messages."""

from typing import Any

from pydantic import TypeAdapter

from openflow.engine.definition import GateCondition
from openflow.engine.gates import GateResult, evaluate_gate

GATE = TypeAdapter(GateCondition)


def leaf(form: str, field: str, **op: Any) -> Any:
    """Build a leaf condition from JSON-style keys."""
    return GATE.validate_python({"form": form, "field": field, **op})


def agg(kind: str, form: str, field: str, **op: Any) -> Any:
    """Build an aggregate condition from JSON-style keys."""
    return GATE.validate_python({"agg": kind, "form": form, "field": field, **op})


QUALIFIED_DATA = {
    "criteria": {"education": {"status": "QUALIFIED"}, "experience": {"status": "QUALIFIED"}}
}


def test_none_gate_passes():
    assert evaluate_gate(None, {}) == GateResult(passed=True, failures=())


def test_wildcard_all_qualified():
    cond = leaf("qs", "criteria.*.status", eq="QUALIFIED")
    assert evaluate_gate(cond, {"qs": [QUALIFIED_DATA]}).passed


def test_wildcard_one_disqualified_fails_with_reason():
    data = {
        "criteria": {"education": {"status": "QUALIFIED"}, "experience": {"status": "DISQUALIFIED"}}
    }
    result = evaluate_gate(leaf("qs", "criteria.*.status", eq="QUALIFIED"), {"qs": [data]})
    assert not result.passed
    assert result.failures == ("qs: criteria.experience.status is DISQUALIFIED, needs QUALIFIED",)


def test_leaf_requires_all_submissions():
    cond = leaf("qs", "ok", eq=True)
    result = evaluate_gate(cond, {"qs": [{"ok": True}, {"ok": False}]})
    assert not result.passed
    assert len(result.failures) == 1


def test_avg_over_submissions():
    cond = agg("avg", "panel", "score", gte=3.5)
    assert evaluate_gate(cond, {"panel": [{"score": 4}, {"score": 3}]}).passed
    result = evaluate_gate(cond, {"panel": [{"score": 3}, {"score": 3}]})
    assert not result.passed
    assert result.failures == ("panel: average of score is 3.0, needs ≥ 3.5",)


def test_avg_failure_never_rounds_into_a_pass():
    # 3.46 rounds to 3.5 at one decimal; the message must show enough digits to differ
    cond = agg("avg", "panel", "score", gte=3.5)
    subs = {"panel": [{"score": 3.46}]}
    result = evaluate_gate(cond, subs)
    assert not result.passed
    assert result.failures == ("panel: average of score is 3.46, needs ≥ 3.5",)
    # lte fails above the operand; the shown value must exceed it too
    over = evaluate_gate(agg("avg", "p", "s", lte=3.5), {"p": [{"s": 3.54}]})
    assert over.failures == ("p: average of s is 3.54, needs ≤ 3.5",)


def test_min_max_aggregates():
    subs = {"p": [{"s": 2}, {"s": 5}]}
    assert evaluate_gate(agg("min", "p", "s", gte=2), subs).passed
    assert not evaluate_gate(agg("max", "p", "s", lt=5), subs).passed


def test_agg_ignores_non_numeric_and_bool():
    subs = {"p": [{"s": 4}, {"s": "x"}, {"s": True}]}
    assert evaluate_gate(agg("avg", "p", "s", eq=4), subs).passed


def test_agg_without_numeric_values_fails_with_reason():
    result = evaluate_gate(agg("avg", "p", "s", gte=1), {"p": [{"s": "x"}]})
    assert not result.passed
    assert "no numeric values" in result.failures[0]


def test_count_submissions():
    cond = agg("count", "panel", "score", gte=2)
    assert evaluate_gate(cond, {"panel": [{"score": 1}, {"x": 1}]}).passed
    result = evaluate_gate(cond, {"panel": [{"score": 1}]})
    assert not result.passed
    assert result.failures == ("panel: count of score is 1, needs ≥ 2",)


def test_no_submissions_is_false_with_reason():
    result = evaluate_gate(leaf("qs", "x", eq=1), {})
    assert not result.passed
    assert result.failures == ("No submissions for form 'qs'",)
    assert not evaluate_gate(agg("count", "qs", "x", gte=0), {"qs": []}).passed


def test_no_match_is_false():
    result = evaluate_gate(leaf("qs", "missing", eq=1), {"qs": [{"x": 1}]})
    assert not result.passed
    assert "no value" in result.failures[0]


def test_all_collects_every_failure():
    cond = {"all": [leaf("a", "x", eq=1), leaf("b", "y", eq=2)]}
    result = evaluate_gate(GATE.validate_python(cond), {"a": [{"x": 0}], "b": [{"y": 0}]})
    assert not result.passed
    assert len(result.failures) == 2


def test_any_passes_if_one_passes_and_lists_all_failures_otherwise():
    cond = GATE.validate_python(
        {"any": [{"form": "a", "field": "x", "eq": 1}, {"form": "b", "field": "y", "eq": 2}]}
    )
    assert evaluate_gate(cond, {"a": [{"x": 1}], "b": [{"y": 0}]}).passed
    result = evaluate_gate(cond, {"a": [{"x": 0}], "b": [{"y": 0}]})
    assert not result.passed
    assert len(result.failures) == 2


def test_not_inverts():
    cond = GATE.validate_python({"not": {"form": "a", "field": "x", "eq": 1}})
    assert evaluate_gate(cond, {"a": [{"x": 2}]}).passed
    result = evaluate_gate(cond, {"a": [{"x": 1}]})
    assert not result.passed
    assert result.failures == ("not (a: x = 1): condition passed but must fail",)


def test_not_over_missing_form_passes():
    # Pinned: a missing form makes the inner condition fail, so `not` over it passes
    cond = GATE.validate_python({"not": {"form": "a", "field": "x", "eq": 1}})
    assert evaluate_gate(cond, {}).passed


def test_any_nested_inside_all():
    cond = GATE.validate_python(
        {
            "all": [
                {"form": "a", "field": "x", "eq": 1},
                {
                    "any": [
                        {"form": "b", "field": "y", "eq": 2},
                        {"form": "c", "field": "z", "eq": 3},
                    ]
                },
            ]
        }
    )
    assert evaluate_gate(cond, {"a": [{"x": 1}], "c": [{"z": 3}], "b": [{"y": 0}]}).passed
    result = evaluate_gate(cond, {"a": [{"x": 1}], "b": [{"y": 0}], "c": [{"z": 0}]})
    assert result.failures == (
        "b: y is 0, needs 2",
        "c: z is 0, needs 3",
    )


def test_eq_one_is_not_true():
    result = evaluate_gate(leaf("a", "x", eq=1), {"a": [{"x": True}]})
    assert result.failures == ("a: x is true, needs 1",)
    assert not evaluate_gate(leaf("a", "x", eq=True), {"a": [{"x": 1}]}).passed


def test_in_operator():
    cond = leaf("a", "x", **{"in": ["red", "blue"]})
    assert evaluate_gate(cond, {"a": [{"x": "red"}]}).passed
    result = evaluate_gate(cond, {"a": [{"x": "green"}]})
    assert not result.passed
    assert result.failures == ("a: x is green, needs in [red, blue]",)


def test_in_with_type_mismatch_fails_without_note():
    result = evaluate_gate(leaf("a", "x", **{"in": [1, 2]}), {"a": [{"x": "1"}]})
    assert result.failures == ("a: x is 1, needs in [1, 2]",)


def test_ne_with_type_mismatch_passes():
    # Different types are never equal, so `ne` holds
    assert evaluate_gate(leaf("a", "x", ne=1), {"a": [{"x": "1"}]}).passed
    assert evaluate_gate(leaf("a", "x", ne=1), {"a": [{"x": True}]}).passed
    result = evaluate_gate(leaf("a", "x", ne=1), {"a": [{"x": 1}]})
    assert result.failures == ("a: x is 1, needs ≠ 1",)


def test_ne_and_comparisons():
    assert evaluate_gate(leaf("a", "x", ne=1), {"a": [{"x": 2}]}).passed
    assert evaluate_gate(leaf("a", "x", gt=1), {"a": [{"x": 2}]}).passed
    assert not evaluate_gate(leaf("a", "x", lt=1), {"a": [{"x": 2}]}).passed
    assert evaluate_gate(leaf("a", "x", lte=2), {"a": [{"x": 2}]}).passed


def test_eq_none_operand():
    assert evaluate_gate(leaf("a", "x", eq=None), {"a": [{"x": None}]}).passed


def test_type_mismatch_is_false_not_error():
    result = evaluate_gate(leaf("a", "x", gt=3), {"a": [{"x": "high"}]})
    assert not result.passed
    assert result.failures == (
        "a: x is high, needs > 3 (values of different types cannot be compared)",
    )
    assert not evaluate_gate(leaf("a", "x", gt=3), {"a": [{"x": True}]}).passed


def test_array_wildcard():
    data = {"items": [{"done": True}, {"done": True}]}
    cond = leaf("check", "items.*.done", eq=True)
    assert evaluate_gate(cond, {"check": [data]}).passed
    data["items"][1]["done"] = False
    result = evaluate_gate(cond, {"check": [data]})
    assert not result.passed
    assert "items.1.done" in result.failures[0]
