"""Tests for form definitions and submission validation."""

from typing import Any
from unittest.mock import ANY

from openflow.engine.forms import (
    PASS_FAIL_REASON_SCHEMA,
    FieldError,
    FormDefinitionDoc,
    UiField,
    check_form_definition,
    validate_submission,
)

REF = {"$ref": "#/$defs/pass_fail_reason"}


def make_form() -> FormDefinitionDoc:
    """Build a valid qualification-style form."""
    return FormDefinitionDoc(
        key="qs",
        title="QS",
        json_schema={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$defs": {"pass_fail_reason": PASS_FAIL_REASON_SCHEMA},
            "type": "object",
            "required": ["criteria", "score"],
            "properties": {
                "criteria": {
                    "type": "object",
                    "required": ["education"],
                    "properties": {"education": REF},
                },
                "score": {"type": "integer", "minimum": 1, "maximum": 5},
                "born": {"type": "string", "format": "date"},
            },
            "additionalProperties": False,
        },
        ui_schema={
            "criteria.education": UiField(widget="pass_fail_reason", label="Edu", order=1),
            "score": UiField(widget="score_1_5", label="Score", order=2),
            "born": UiField(widget="date", label="Born", order=3),
        },
    )


def good_data() -> dict[str, Any]:
    """Build a submission that satisfies make_form."""
    return {"criteria": {"education": {"status": "QUALIFIED"}}, "score": 3}


def test_valid_submission_no_errors() -> None:
    assert validate_submission(make_form(), good_data()) == []


def test_check_valid_form_has_no_problems() -> None:
    assert check_form_definition(make_form()) == []


def test_disqualified_requires_reason() -> None:
    data = good_data()
    data["criteria"]["education"] = {"status": "DISQUALIFIED", "reason": ""}
    assert FieldError("criteria.education.reason", ANY) in validate_submission(make_form(), data)


def test_disqualified_missing_reason() -> None:
    data = good_data()
    data["criteria"]["education"] = {"status": "DISQUALIFIED"}
    assert FieldError("criteria.education.reason", ANY) in validate_submission(make_form(), data)


def test_disqualified_blank_reason() -> None:
    data = good_data()
    data["criteria"]["education"] = {"status": "DISQUALIFIED", "reason": "   "}
    assert FieldError("criteria.education.reason", ANY) in validate_submission(make_form(), data)


def test_disqualified_with_reason_ok() -> None:
    data = good_data()
    data["criteria"]["education"] = {"status": "DISQUALIFIED", "reason": "no degree"}
    assert validate_submission(make_form(), data) == []


def test_score_out_of_range() -> None:
    data = good_data()
    data["score"] = 6
    assert FieldError("score", ANY) in validate_submission(make_form(), data)


def test_missing_required_names_property() -> None:
    errors = validate_submission(make_form(), {"criteria": {"education": {"status": "QUALIFIED"}}})
    assert FieldError("score", ANY) in errors


def test_additional_property_names_key() -> None:
    data = good_data()
    data["extra"] = 1
    assert FieldError("extra", ANY) in validate_submission(make_form(), data)


def test_date_format_checked() -> None:
    data = good_data()
    data["born"] = "not-a-date"
    assert FieldError("born", ANY) in validate_submission(make_form(), data)


def test_errors_sorted_by_path() -> None:
    errors = validate_submission(make_form(), {"extra": 1})
    paths = [error.path for error in errors]
    assert paths == sorted(paths)


def test_ui_field_without_schema_property() -> None:
    form = make_form()
    form.ui_schema["foo"] = UiField(widget="text", label="Foo", order=9)
    assert "UI field 'foo' has no schema property" in check_form_definition(form)


def test_invalid_json_schema_reported() -> None:
    form = make_form()
    form.json_schema = {"type": "nonsense"}
    problems = check_form_definition(form)
    assert len(problems) == 1
    assert "invalid JSON Schema" in problems[0]


def test_pass_fail_reason_must_use_ref() -> None:
    form = make_form()
    form.json_schema["properties"]["criteria"]["properties"]["education"] = {"type": "object"}
    assert any("criteria.education" in p for p in check_form_definition(form))


def test_pass_fail_reason_defs_missing_or_changed() -> None:
    form = make_form()
    form.json_schema["$defs"]["pass_fail_reason"] = {"type": "object"}
    assert any("$defs" in p for p in check_form_definition(form))
    del form.json_schema["$defs"]
    assert any("$defs" in p for p in check_form_definition(form))


def test_score_schema_must_be_exact() -> None:
    form = make_form()
    form.json_schema["properties"]["score"] = {"type": "integer", "minimum": 0, "maximum": 5}
    assert any("score" in p for p in check_form_definition(form))


def test_unresolvable_ref_reported() -> None:
    form = make_form()
    form.json_schema["properties"]["born"] = {"$ref": "#/$defs/nope"}
    problems = check_form_definition(form)
    assert any("#/$defs/nope" in p and "cannot be resolved" in p for p in problems)


def test_score_allows_extra_title() -> None:
    form = make_form()
    form.json_schema["properties"]["score"]["title"] = "Score"
    assert check_form_definition(form) == []
