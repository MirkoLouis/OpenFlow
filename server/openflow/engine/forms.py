"""Form definitions (JSON Schema + UI schema) and submission validation. Pure, no I/O."""

import re
from dataclasses import dataclass
from typing import Any, Literal, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

from openflow.engine.definition import StrictModel

Widget = Literal["text", "number", "date", "select", "score_1_5", "pass_fail_reason", "checklist"]

# Shared subschema for pass_fail_reason widgets: a non-blank reason is required on DISQUALIFIED
PASS_FAIL_REASON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"enum": ["QUALIFIED", "DISQUALIFIED"]},
        "reason": {"type": "string"},
    },
    "required": ["status"],
    "additionalProperties": False,
    "if": {"properties": {"status": {"const": "DISQUALIFIED"}}, "required": ["status"]},
    "then": {
        "required": ["reason"],
        "properties": {"reason": {"type": "string", "minLength": 1, "pattern": "\\S"}},
    },
}

# The only schema a pass_fail_reason property may be: a $ref to the shared $defs entry
PASS_FAIL_REASON_REF: dict[str, str] = {"$ref": "#/$defs/pass_fail_reason"}
# Keywords a score_1_5 property must carry exactly (extra annotations such as title are fine)
SCORE_1_5_SCHEMA: dict[str, Any] = {"type": "integer", "minimum": 1, "maximum": 5}

# Keywords whose values are data, not subschemas: a "$ref" key inside them is not a reference
DATA_KEYWORDS = frozenset({"const", "default", "enum", "examples"})
# Keywords mapping arbitrary names to subschemas: their keys are names, never keywords
NAME_MAP_KEYWORDS = frozenset({"properties", "patternProperties", "$defs", "definitions"})


class UiField(StrictModel):
    """Presentation metadata for one schema property."""

    widget: Widget
    label: str
    order: int
    help: str | None = None


class FormDefinitionDoc(StrictModel):
    """A form: a JSON Schema plus UI hints keyed by (dotted) property path."""

    key: str
    title: str
    json_schema: dict[str, Any]
    ui_schema: dict[str, UiField]


@dataclass(frozen=True)
class FieldError:
    """One validation failure at a dotted path ("" for the root)."""

    path: str
    message: str


def _resolve_property(schema: dict[str, Any], dotted_key: str) -> dict[str, Any] | None:
    """Walk nested `properties` along a dotted key; None if any segment is missing."""
    node: dict[str, Any] = schema
    for segment in dotted_key.split("."):
        properties = node.get("properties")
        if not isinstance(properties, dict) or segment not in properties:
            return None
        child = cast(dict[str, Any], properties)[segment]
        if not isinstance(child, dict):
            return None
        node = cast(dict[str, Any], child)
    return node


def _check_ui_field(schema: dict[str, Any], key: str, field: UiField, problems: list[str]) -> None:
    """Append problems for one ui field's schema property."""
    prop = _resolve_property(schema, key)
    if prop is None:
        problems.append(f"UI field '{key}' has no schema property")
        return
    # pass_fail_reason must reference the shared subschema
    if field.widget == "pass_fail_reason" and prop != PASS_FAIL_REASON_REF:
        problems.append(f"UI field '{key}' must use {{'$ref': '#/$defs/pass_fail_reason'}}")
    # score_1_5 must be an integer in 1..5
    if field.widget == "score_1_5" and any(
        prop.get(name) != value for name, value in SCORE_1_5_SCHEMA.items()
    ):
        problems.append(
            f"UI field '{key}' (score_1_5) must be an integer with minimum 1 and maximum 5"
        )


def _collect_refs(node: Any, names_are_keys: bool = False) -> list[str]:
    """Collect every string `$ref` keyword in a schema, skipping const/default/enum/examples data.

    `names_are_keys` marks a mapping like `properties`, whose keys are user names, so a
    property called "default" or "$ref" is still treated as a subschema holder.
    """
    refs: list[str] = []
    if isinstance(node, dict):
        for key, value in cast(dict[str, Any], node).items():
            # Under a name map every value is a subschema; otherwise keys are keywords
            if names_are_keys:
                refs.extend(_collect_refs(value))
                continue
            # Data keywords hold instance data, never references
            if key in DATA_KEYWORDS:
                continue
            # A $ref keyword holds a string
            if key == "$ref" and isinstance(value, str):
                refs.append(value)
                continue
            refs.extend(_collect_refs(value, names_are_keys=key in NAME_MAP_KEYWORDS))
    elif isinstance(node, list):
        for item in cast(list[Any], node):
            refs.extend(_collect_refs(item))
    return refs


def _unresolvable_refs(schema: dict[str, Any], skip: frozenset[str] = frozenset()) -> list[str]:
    """Problems for each $ref (except those in `skip`) that does not resolve in the schema."""
    resource = Resource.from_contents(schema, default_specification=DRAFT202012)
    registry = Registry[Any]().with_resource("", resource)
    resolver = registry.resolver()
    problems: list[str] = []
    for ref in _collect_refs(schema):
        # Refs already explained by another problem are not reported twice
        if ref in skip:
            continue
        # Unresolvable refs would crash every submission at validation time
        try:
            resolver.lookup(ref)
        except Unresolvable:
            problems.append(f"$ref '{ref}' cannot be resolved within the schema")
    return problems


def check_form_definition(doc: FormDefinitionDoc) -> list[str]:
    """Return publish-time problems with a form definition (empty means valid)."""
    # An invalid schema makes every other check meaningless
    try:
        Draft202012Validator.check_schema(doc.json_schema)
    except SchemaError as error:
        return [f"invalid JSON Schema: {error.message}"]

    # The shared subschema must be declared verbatim when any field uses it
    uses_shared = any(f.widget == "pass_fail_reason" for f in doc.ui_schema.values())
    defs: Any = doc.json_schema.get("$defs")
    declared: Any = (
        cast(dict[str, Any], defs).get("pass_fail_reason") if isinstance(defs, dict) else None
    )
    # A missing declaration is reported once, by the $defs problem below, not per dangling ref
    skip: frozenset[str] = frozenset()
    if uses_shared and declared is None:
        skip = frozenset({PASS_FAIL_REASON_REF["$ref"]})
    problems: list[str] = _unresolvable_refs(doc.json_schema, skip)
    for key, field in doc.ui_schema.items():
        _check_ui_field(doc.json_schema, key, field, problems)
    if uses_shared and declared != PASS_FAIL_REASON_SCHEMA:
        problems.append("$defs.pass_fail_reason is missing or differs from the shared subschema")
    return problems


def _field_errors(error: ValidationError) -> list[FieldError]:
    """FieldErrors for one error; required/additionalProperties name each property."""
    base = [str(part) for part in error.absolute_path]
    instance: Any = error.instance
    # Every missing required name gets its own path and message
    if error.validator == "required" and isinstance(instance, dict):
        required = cast(list[str], error.validator_value)
        return [
            FieldError(".".join([*base, name]), f"'{name}' is a required property")
            for name in required
            if name not in instance
        ]
    # Offending keys: those matching neither `properties` nor `patternProperties`
    if error.validator == "additionalProperties" and isinstance(instance, dict):
        schema = cast(dict[str, Any], error.schema)
        declared = cast(dict[str, Any], schema.get("properties", {}))
        patterns = list(cast(dict[str, Any], schema.get("patternProperties", {})))
        extras = [
            name
            for name in cast(dict[str, Any], instance)
            if name not in declared and not any(re.search(p, name) for p in patterns)
        ]
        if extras:
            return [FieldError(".".join([*base, name]), error.message) for name in extras]
    return [FieldError(".".join(base), error.message)]


def validate_submission(doc: FormDefinitionDoc, data: dict[str, Any]) -> list[FieldError]:
    """Validate submitted data against the form's schema; errors sorted by path."""
    validator = Draft202012Validator(
        doc.json_schema, format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    errors: list[FieldError] = []
    # The stub's second iter_errors overload is partially unknown
    raw_errors = cast(
        list[ValidationError],
        list(validator.iter_errors(data)),  # pyright: ignore[reportUnknownMemberType]
    )
    for error in raw_errors:
        errors.extend(_field_errors(error))
    # Several required errors on one object name the same fields: report each once
    return sorted(set(errors), key=lambda e: (e.path, e.message))
