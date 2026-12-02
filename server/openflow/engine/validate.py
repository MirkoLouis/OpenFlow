"""Publish validator and transition helpers over a PipelineDefinition. Pure: no I/O."""

from collections import deque

from openflow.engine.definition import (
    SYSTEM_STAGES,
    TERMINALS,
    AllCondition,
    AnyCondition,
    GateCondition,
    NotCondition,
    PipelineDefinition,
)

# Targets every non-terminal stage can always reach
EXIT_STAGES = frozenset({"not_selected", "withdrawn"})


def gate_forms(condition: GateCondition) -> list[str]:
    """Collect the form keys a gate references, recursing through all/any/not."""
    # Composite conditions: collect from every child
    if isinstance(condition, AllCondition):
        return [form for child in condition.all for form in gate_forms(child)]
    if isinstance(condition, AnyCondition):
        return [form for child in condition.any for form in gate_forms(child)]
    # `not` wraps a single child
    if isinstance(condition, NotCondition):
        return gate_forms(condition.not_)
    # Leaf and aggregate conditions name one form
    return [condition.form]


def allowed_targets(definition: PipelineDefinition, from_stage: str) -> set[str]:
    """Declared transitions plus the exits; terminals and unknown stages have none."""
    # Terminals are final
    if from_stage in TERMINALS:
        return set()
    # `applied` uses its own transition list
    if from_stage == "applied":
        return set(definition.applied_transitions) | EXIT_STAGES
    # Find the declaring stage by key
    for stage in definition.stages:
        if stage.key == from_stage:
            return set(stage.transitions) | EXIT_STAGES
    return set()


def forward_targets(definition: PipelineDefinition, from_stage: str) -> set[str]:
    """Stages later in list order than from_stage, plus hired; terminals have none."""
    # Terminals are final
    if from_stage in TERMINALS:
        return set()
    keys = [stage.key for stage in definition.stages]
    # `applied` precedes every stage
    if from_stage == "applied":
        return set(keys) | {"hired"}
    # An unknown stage yields only hired
    if from_stage not in keys:
        return {"hired"}
    return set(keys[keys.index(from_stage) + 1 :]) | {"hired"}


def _check_keys(definition: PipelineDefinition) -> list[str]:
    """Stage keys must be unique and must not clash with system keys."""
    problems: list[str] = []
    seen: set[str] = set()
    # Check each stage key in list order
    for stage in definition.stages:
        # Reserved system keys are not allowed
        if stage.key in SYSTEM_STAGES:
            problems.append(f"Stage key '{stage.key}' is reserved")
        # Repeated keys are not allowed
        elif stage.key in seen:
            problems.append(f"Stage key '{stage.key}' is used more than once")
        seen.add(stage.key)
    return problems


def _check_transitions(definition: PipelineDefinition) -> list[str]:
    """Every transition target must be a stage key or a terminal (never `applied`)."""
    valid = {stage.key for stage in definition.stages} | TERMINALS
    problems: list[str] = []
    # Targets out of `applied`
    for target in definition.applied_transitions:
        if target not in valid:
            problems.append(f"Applied moves to unknown stage '{target}'")
    # Targets out of each stage
    for stage in definition.stages:
        for target in stage.transitions:
            if target not in valid:
                problems.append(f"Stage '{stage.key}' moves to unknown stage '{target}'")
    return problems


def _reachable(definition: PipelineDefinition) -> set[str]:
    """Breadth-first search over allowed_targets, starting at `applied`."""
    seen = {"applied"}
    queue = deque(["applied"])
    # Visit each stage once, following every allowed target
    while queue:
        current = queue.popleft()
        for target in allowed_targets(definition, current):
            # Skip stages already visited
            if target in seen:
                continue
            seen.add(target)
            queue.append(target)
    return seen


def _check_reachability(definition: PipelineDefinition) -> list[str]:
    """Every stage and `hired` must be reachable from `applied`."""
    reachable = _reachable(definition)
    # Any declared stage the search never reached is a problem
    problems = [
        f"Stage '{stage.key}' can't be reached from Applied"
        for stage in definition.stages
        if stage.key not in reachable
    ]
    # Every pipeline must be able to end in a hire
    if "hired" not in reachable:
        problems.append("Hired can't be reached from Applied")
    return problems


def _check_forms_and_roles(
    definition: PipelineDefinition, form_keys: set[str], role_keys: set[str]
) -> list[str]:
    """form_key must exist in the form set and allowed_roles in the org's roles."""
    problems: list[str] = []
    for stage in definition.stages:
        # A stage's form must exist
        if stage.form_key is not None and stage.form_key not in form_keys:
            problems.append(f"Stage '{stage.key}' uses unknown form '{stage.form_key}'")
        # Each allowed role must exist
        for role in stage.allowed_roles:
            if role not in role_keys:
                problems.append(f"Stage '{stage.key}' allows unknown role '{role}'")
    return problems


def _check_gates(definition: PipelineDefinition) -> list[str]:
    """A gate may only use forms belonging to its own or an earlier stage (list order)."""
    # First stage index that collects each form
    form_stage: dict[str, int] = {}
    for index, stage in enumerate(definition.stages):
        # Keep the earliest owner of each form
        if stage.form_key is not None:
            form_stage.setdefault(stage.form_key, index)
    problems: list[str] = []
    # Check each gated stage
    for index, stage in enumerate(definition.stages):
        # Stages without a gate have nothing to check
        if stage.gate is None:
            continue
        # Each distinct form the gate uses, in first-use order
        for form in dict.fromkeys(gate_forms(stage.gate)):
            owner = form_stage.get(form)
            # No stage collects this form
            if owner is None:
                problems.append(
                    f"Gate on '{stage.key}' uses form '{form}' which belongs to no stage"
                )
            # The form is collected only after this gate runs
            elif owner > index:
                later = definition.stages[owner].key
                problems.append(
                    f"Gate on '{stage.key}' uses form '{form}' from a later stage '{later}'"
                )
    return problems


def validate_definition(
    definition: PipelineDefinition, form_keys: set[str], role_keys: set[str]
) -> list[str]:
    """Return every problem in plain words; an empty list means the definition is valid."""
    return [
        *_check_keys(definition),
        *_check_transitions(definition),
        *_check_reachability(definition),
        *_check_forms_and_roles(definition, form_keys, role_keys),
        *_check_gates(definition),
    ]
