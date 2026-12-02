"""Publish validator: one test per rule, asserting the plain-words message."""

from typing import Any

from openflow.engine.definition import PipelineDefinition
from openflow.engine.validate import allowed_targets, forward_targets, validate_definition


def stage(key: str, **overrides: Any) -> dict[str, Any]:
    """Minimal stage payload; overrides replace fields."""
    base: dict[str, Any] = {
        "key": key,
        "name": key.title(),
        "milestone": "screening",
        "form_key": None,
        "gate": None,
        "transitions": [],
    }
    return base | overrides


def definition_with(
    *stages: dict[str, Any], applied: list[str] | None = None
) -> PipelineDefinition:
    """Build a definition; `applied` defaults to the first stage."""
    if applied is None:
        applied = [stages[0]["key"]] if stages else []
    return PipelineDefinition.model_validate(
        {"schema_version": 1, "applied_transitions": applied, "stages": list(stages)}
    )


def valid_pipeline() -> PipelineDefinition:
    """screen -> panel -> hired."""
    return definition_with(
        stage("screen", transitions=["panel"]),
        stage("panel", transitions=["hired"]),
    )


def test_valid_minimal_pipeline_has_no_problems():
    assert validate_definition(valid_pipeline(), set(), set()) == []


def test_rejects_system_key():
    problems = validate_definition(definition_with(stage("hired")), set(), set())
    assert "Stage key 'hired' is reserved" in problems


def test_rejects_applied_key():
    problems = validate_definition(definition_with(stage("applied")), set(), set())
    assert "Stage key 'applied' is reserved" in problems


def test_duplicate_stage_keys():
    d = definition_with(stage("screen", transitions=["hired"]), stage("screen"))
    assert "Stage key 'screen' is used more than once" in validate_definition(d, set(), set())


def test_unknown_transition_target():
    d = definition_with(stage("screen", transitions=["nowhere", "hired"]))
    assert "Stage 'screen' moves to unknown stage 'nowhere'" in validate_definition(d, set(), set())


def test_applied_is_not_a_target():
    d = definition_with(stage("screen", transitions=["applied", "hired"]))
    assert "Stage 'screen' moves to unknown stage 'applied'" in validate_definition(d, set(), set())


def test_unknown_applied_target():
    d = definition_with(stage("screen", transitions=["hired"]), applied=["screen", "ghost"])
    assert "Applied moves to unknown stage 'ghost'" in validate_definition(d, set(), set())


def test_unreachable_stage():
    d = definition_with(
        stage("screen", transitions=["hired"]),
        stage("ranking", transitions=["hired"]),
    )
    assert "Stage 'ranking' can't be reached from Applied" in validate_definition(d, set(), set())


def test_hired_unreachable():
    d = definition_with(stage("screen"))
    assert "Hired can't be reached from Applied" in validate_definition(d, set(), set())


def test_terminal_target_is_valid():
    d = definition_with(stage("screen", transitions=["hired", "not_selected"]))
    assert validate_definition(d, set(), set()) == []


def test_unknown_form_key():
    d = definition_with(stage("screen", form_key="missing", transitions=["hired"]))
    assert "Stage 'screen' uses unknown form 'missing'" in validate_definition(d, set(), set())


def test_known_form_key_ok():
    d = definition_with(stage("screen", form_key="f", transitions=["hired"]))
    assert validate_definition(d, {"f"}, set()) == []


def test_gate_references_later_form():
    gate = {"all": [{"not": {"form": "panel_form", "field": "x", "eq": 1}}]}
    d = definition_with(
        stage("screen", gate=gate, transitions=["panel"]),
        stage("panel", form_key="panel_form", transitions=["hired"]),
    )
    problems = validate_definition(d, {"panel_form"}, set())
    assert "Gate on 'screen' uses form 'panel_form' from a later stage 'panel'" in problems


def test_gate_on_own_and_earlier_form_ok():
    gate = {
        "any": [
            {"form": "a_form", "field": "x", "eq": 1},
            {"agg": "avg", "form": "b_form", "field": "s", "gte": 3},
        ]
    }
    d = definition_with(
        stage("st_a", form_key="a_form", transitions=["st_b"]),
        stage("st_b", form_key="b_form", gate=gate, transitions=["hired"]),
    )
    assert validate_definition(d, {"a_form", "b_form"}, set()) == []


def test_gate_form_without_stage():
    gate = {"form": "orphan", "field": "x", "eq": 1}
    d = definition_with(stage("screen", gate=gate, transitions=["hired"]))
    problems = validate_definition(d, {"orphan"}, set())
    assert "Gate on 'screen' uses form 'orphan' which belongs to no stage" in problems


def test_unknown_role():
    d = definition_with(stage("screen", allowed_roles=["school_head"], transitions=["hired"]))
    problems = validate_definition(d, set(), {"hr_admin"})
    assert "Stage 'screen' allows unknown role 'school_head'" in problems


def test_reports_all_problems_at_once():
    d = definition_with(stage("screen", form_key="x", allowed_roles=["r"]))
    assert len(validate_definition(d, set(), set())) == 3


def test_allowed_targets_always_include_exits():
    assert {"not_selected", "withdrawn"} <= allowed_targets(valid_pipeline(), "screen")
    assert "panel" in allowed_targets(valid_pipeline(), "screen")


def test_applied_targets_use_applied_transitions():
    assert allowed_targets(valid_pipeline(), "applied") == {"screen", "not_selected", "withdrawn"}


def test_terminal_has_no_targets():
    assert allowed_targets(valid_pipeline(), "hired") == set()
    assert allowed_targets(valid_pipeline(), "withdrawn") == set()


def test_forward_targets_by_list_order():
    d = definition_with(
        stage("st_a", transitions=["st_b"]),
        stage("st_b", transitions=["st_c"]),
        stage("st_c", transitions=["hired"]),
    )
    assert forward_targets(d, "st_a") == {"st_b", "st_c", "hired"}
    assert forward_targets(d, "st_b") == {"st_c", "hired"}
    assert forward_targets(d, "st_c") == {"hired"}
    assert forward_targets(d, "applied") == {"st_a", "st_b", "st_c", "hired"}


def test_unknown_stage_has_no_allowed_targets():
    # Pins current behaviour: an unknown stage has no targets (not even the exits)
    assert allowed_targets(valid_pipeline(), "ghost") == set()


def test_unknown_stage_forward_targets_only_hired():
    assert forward_targets(valid_pipeline(), "ghost") == {"hired"}


def test_stage_reachable_only_via_applied_transitions():
    # `ranking` has no incoming stage transition; only applied points at it
    d = definition_with(
        stage("screen", transitions=["hired"]),
        stage("ranking", transitions=["hired"]),
        applied=["screen", "ranking"],
    )
    assert validate_definition(d, set(), set()) == []
    assert allowed_targets(d, "applied") == {"screen", "ranking", "not_selected", "withdrawn"}
