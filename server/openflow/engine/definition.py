"""Pipeline definition models: the schema stored in pipeline_versions.definition."""

from typing import Annotated, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag, model_validator

from openflow.engine.paths import parse_path

# System stages: `applied` is the start, the other three are terminal
SYSTEM_STAGES = ("applied", "hired", "not_selected", "withdrawn")
TERMINALS = frozenset({"hired", "not_selected", "withdrawn"})

Milestone = Literal[
    "applied",
    "screening",
    "assessment",
    "interview",
    "decision",
    "offer",
    "hired",
    "not_selected",
    "withdrawn",
]

# Comparison operators a leaf or aggregate condition may carry (exactly one).
# "in_" is the attribute name (`in` is a Python keyword); the JSON key and messages say "in".
COMPARISON_OPS = ("eq", "ne", "gt", "gte", "lt", "lte", "in_")


class StrictModel(BaseModel):
    """Base for every definition model: unknown keys are errors."""

    model_config = ConfigDict(extra="forbid")


# --- on_enter actions (validated at publish, executed in a later phase) ---


class SendEmailAction(StrictModel):
    """Send an email using a named template."""

    type: Literal["send_email"]
    template: str


class GenerateDocumentAction(StrictModel):
    """Generate a document from a named template."""

    type: Literal["generate_document"]
    template: str


class NotifyRoleAction(StrictModel):
    """Notify everyone holding a role."""

    type: Literal["notify_role"]
    role: str


class RemindAfterDaysAction(StrictModel):
    """Remind after a number of days."""

    type: Literal["remind_after_days"]
    days: int = Field(gt=0)


OnEnterAction = Annotated[
    SendEmailAction | GenerateDocumentAction | NotifyRoleAction | RemindAfterDaysAction,
    Field(discriminator="type"),
]


# --- gate conditions ---


class FormFieldCondition(StrictModel):
    """Shared shape of leaf and aggregate conditions: a form, a field path and one operator."""

    # extra="forbid" is inherited from StrictModel; populate_by_name lets `in_` be set by name
    model_config = ConfigDict(populate_by_name=True)

    form: str
    field: str
    eq: Any = None
    ne: Any = None
    gt: Any = None
    gte: Any = None
    lt: Any = None
    lte: Any = None
    # `in` is a Python keyword, so the attribute is `in_` and the JSON key is "in"
    in_: Any = Field(default=None, alias="in")

    @model_validator(mode="after")
    def check_single_operator_and_path(self) -> FormFieldCondition:
        """Require exactly one operator (None is a legal operand) and a well-formed path."""
        # Operators present in the payload (explicit None counts)
        used = [op for op in COMPARISON_OPS if op in self.model_fields_set]
        # Zero or several operators are ambiguous
        if len(used) != 1:
            raise ValueError(
                f"Exactly one operator of eq, ne, gt, gte, lt, lte, in is required; got {len(used)}"
            )
        parse_path(self.field)
        return self


class LeafCondition(FormFieldCondition):
    """True when every matched value of the form's submissions satisfies the operator."""


class AggregateCondition(FormFieldCondition):
    """Aggregates the numeric values across submissions, then compares the result."""

    agg: Literal["avg", "min", "max", "count"]


class AllCondition(StrictModel):
    """True when every child condition is true."""

    all: list[GateCondition]


class AnyCondition(StrictModel):
    """True when at least one child condition is true."""

    any: list[GateCondition]


class NotCondition(StrictModel):
    """Negates the child condition."""

    # `not` is a keyword: the attribute is `not_`, the JSON key is "not"
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    not_: GateCondition = Field(alias="not")


def gate_tag(value: Any) -> str | None:
    """Pick the union member from whichever key is present (dict) or from the class (instance)."""
    if isinstance(value, dict):
        keys: set[Any] = set(cast("dict[Any, Any]", value))
        # Composite and aggregate keys take priority over the generic form key
        for tag in ("all", "any", "not", "agg"):
            if tag in keys:
                return tag
        # A bare form key means a leaf condition
        return "leaf" if "form" in keys else None
    # Already-built model instances map back by class
    tags: dict[type[Any], str] = {
        AllCondition: "all",
        AnyCondition: "any",
        NotCondition: "not",
        AggregateCondition: "agg",
        LeafCondition: "leaf",
    }
    return tags.get(cast("type[Any]", type(value)))


GateCondition = Annotated[
    Annotated[AllCondition, Tag("all")]
    | Annotated[AnyCondition, Tag("any")]
    | Annotated[NotCondition, Tag("not")]
    | Annotated[AggregateCondition, Tag("agg")]
    | Annotated[LeafCondition, Tag("leaf")],
    Discriminator(gate_tag),
]

AllCondition.model_rebuild()
AnyCondition.model_rebuild()
NotCondition.model_rebuild()


# --- stages and pipeline ---


class StageDefinition(StrictModel):
    """One stage of a pipeline."""

    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    name: str
    milestone: Milestone
    form_key: str | None
    gate: GateCondition | None
    transitions: list[str]
    allowed_roles: list[str] = []
    on_enter: list[OnEnterAction] = []
    applicant_text: dict[str, str] = {}


class PipelineDefinition(StrictModel):
    """A whole pipeline: the targets out of `applied` plus the ordered stage list."""

    schema_version: Literal[1]
    applied_transitions: list[str]
    stages: list[StageDefinition]
