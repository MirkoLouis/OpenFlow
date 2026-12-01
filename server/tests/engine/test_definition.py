"""Definition models: parsing of the gate DSL, on_enter actions and stage constraints."""

import pytest
from pydantic import TypeAdapter, ValidationError

from openflow.engine.definition import (
    AggregateCondition,
    AllCondition,
    AnyCondition,
    GateCondition,
    LeafCondition,
    NotCondition,
    PipelineDefinition,
    StageDefinition,
)
from openflow.engine.paths import parse_path

GATE = TypeAdapter(GateCondition)


def test_leaf_needs_exactly_one_op():
    with pytest.raises(ValidationError):
        LeafCondition(form="f", field="a", eq=1, gt=2)
    with pytest.raises(ValidationError):
        LeafCondition(form="f", field="a")


def test_leaf_accepts_in_alias_and_falsy_values():
    assert isinstance(GATE.validate_python({"form": "f", "field": "a", "in": ["x"]}), LeafCondition)
    assert isinstance(GATE.validate_python({"form": "f", "field": "a", "eq": None}), LeafCondition)


def test_each_json_shape_parses_to_its_class():
    leaf = {"form": "f", "field": "a.*.b", "eq": "QUALIFIED"}
    assert isinstance(GATE.validate_python(leaf), LeafCondition)
    assert isinstance(GATE.validate_python({"all": [leaf]}), AllCondition)
    assert isinstance(GATE.validate_python({"any": [leaf]}), AnyCondition)
    assert isinstance(GATE.validate_python({"not": leaf}), NotCondition)
    agg = GATE.validate_python({"agg": "avg", "form": "f", "field": "score", "gte": 3.5})
    assert isinstance(agg, AggregateCondition)


def test_nested_composites_parse():
    parsed = GATE.validate_python(
        {"all": [{"not": {"any": [{"form": "f", "field": "a", "eq": 1}]}}]}
    )
    assert isinstance(parsed, AllCondition)
    assert isinstance(parsed.all[0], NotCondition)


@pytest.mark.parametrize(
    "bad",
    [
        {"unknown": 1},
        {"form": "f", "field": "a", "eq": 1, "extra": 2},
        {"agg": "sum", "form": "f", "field": "a", "eq": 1},
        {"form": "f", "field": "a..b", "eq": 1},
        {"all": [], "any": []},
        "not a dict",
    ],
)
def test_bad_gate_shapes_rejected(bad: object):
    with pytest.raises(ValidationError):
        GATE.validate_python(bad)


def stage_payload(**overrides: object) -> dict[str, object]:
    """Minimal valid stage payload with overrides."""
    base: dict[str, object] = {
        "key": "screen",
        "name": "Screen",
        "milestone": "screening",
        "form_key": None,
        "gate": None,
        "transitions": [],
    }
    return base | overrides


def test_stage_key_pattern():
    StageDefinition.model_validate(stage_payload())
    for bad in ("A", "1a", "a", "has-dash", "x" * 42):
        with pytest.raises(ValidationError):
            StageDefinition.model_validate(stage_payload(key=bad))


def test_stage_rejects_unknown_field_and_milestone():
    with pytest.raises(ValidationError):
        StageDefinition.model_validate(stage_payload(surprise=1))
    with pytest.raises(ValidationError):
        StageDefinition.model_validate(stage_payload(milestone="nope"))


def test_on_enter_discriminated_by_type():
    stage = StageDefinition.model_validate(
        stage_payload(
            on_enter=[
                {"type": "send_email", "template": "t"},
                {"type": "generate_document", "template": "d"},
                {"type": "notify_role", "role": "hr_admin"},
                {"type": "remind_after_days", "days": 3},
            ]
        )
    )
    assert [action.type for action in stage.on_enter] == [
        "send_email",
        "generate_document",
        "notify_role",
        "remind_after_days",
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "remind_after_days", "days": 0},
        {"type": "send_email"},
        {"type": "run_script", "template": "x"},
    ],
)
def test_on_enter_bad_actions_rejected(bad: dict[str, object]):
    with pytest.raises(ValidationError):
        StageDefinition.model_validate(stage_payload(on_enter=[bad]))


def test_pipeline_schema_version_must_be_1():
    payload = {"schema_version": 2, "applied_transitions": [], "stages": []}
    with pytest.raises(ValidationError):
        PipelineDefinition.model_validate(payload)
    ok = PipelineDefinition.model_validate({**payload, "schema_version": 1})
    assert ok.stages == []


def test_parse_path():
    assert parse_path("criteria.*.status") == ("criteria", "*", "status")
    for bad in ("", "a..b", ".a", "a."):
        with pytest.raises(ValueError):
            parse_path(bad)


def test_aggregate_needs_exactly_one_operator():
    base = {"agg": "avg", "form": "f", "field": "score"}
    # Missing operator
    with pytest.raises(ValidationError):
        GATE.validate_python(base)
    # Doubled operator
    with pytest.raises(ValidationError):
        GATE.validate_python({**base, "gte": 3, "lte": 5})


def test_agg_without_form_or_field_raises():
    with pytest.raises(ValidationError):
        GATE.validate_python({"agg": "avg", "field": "score", "gte": 3})
    with pytest.raises(ValidationError):
        GATE.validate_python({"agg": "avg", "form": "f", "gte": 3})
