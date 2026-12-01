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
    if isinstance(condition, AllCondition):
        return [form for child in condition.all for form in gate_forms(child)]
    if isinstance(condition, AnyCondition):
        return [form for child in condition.any for form in gate_forms(child)]
    if isinstance(condition, NotCondition):
        return gate_forms(condition.not_)
    return [condition.form]


def allowed_targets(definition: PipelineDefinition, from_stage: str) -> set[str]:
    """Declared transitions plus the exits; terminals and unknown stages have none."""
    if from_stage in TERMINALS:
        return set()
    if from_stage == "applied":
        return set(definition.applied_transitions) | EXIT_STAGES
    for stage in definition.stages:
        if stage.key == from_stage:
            return set(stage.transitions) | EXIT_STAGES
    return set()


def forward_targets(definition: PipelineDefinition, from_stage: str) -> set[str]:
    """Stages later in list order than from_stage, plus hired; terminals have none."""
    if from_stage in TERMINALS:
        return set()
    keys = [stage.key for stage in definition.stages]
    # `applied` precedes every stage; an unknown stage yields only hired
    start = (
        0
        if from_stage == "applied"
        else (keys.index(from_stage) + 1 if from_stage in keys else len(keys))
    )
    return set(keys[start:]) | {"hired"}


def _check_keys(definition: PipelineDefinition) -> list[str]:
    """Stage keys must be unique and must not clash with system keys."""
    problems: list[str] = []
    seen: set[str] = set()
    for stage in definition.stages:
        if stage.key in SYSTEM_STAGES:
            problems.append(f"Stage key '{stage.key}' is reserved")
        elif stage.key in seen:
            problems.append(f"Stage key '{stage.key}' is used more than once")
        seen.add(stage.key)
    return problems


def _check_transitions(definition: PipelineDefinition) -> list[str]:
    """Every transition target must be a stage key or a terminal (never `applied`)."""
    valid = {stage.key for stage in definition.stages} | TERMINALS
    problems: list[str] = []
    for target in definition.applied_transitions:
        if target not in valid:
            problems.append(f"Applied moves to unknown stage '{target}'")
    for stage in definition.stages:
        for target in stage.transitions:
            if target not in valid:
                problems.append(f"Stage '{stage.key}' moves to unknown stage '{target}'")
    return problems


def _reachable(definition: PipelineDefinition) -> set[str]:
    """Breadth-first search over allowed_targets, starting at `applied`."""
    seen = {"applied"}
    queue = deque(["applied"])
    while queue:
        current = queue.popleft()
        for target in allowed_targets(definition, current):
            if target in seen:
                continue
            seen.add(target)
            queue.append(target)
    return seen


def _check_reachability(definition: PipelineDefinition) -> list[str]:
    """Every stage and `hired` must be reachable from `applied`."""
    reachable = _reachable(definition)
    problems = [
        f"Stage '{stage.key}' can't be reached from Applied"
        for stage in definition.stages
        if stage.key not in reachable
    ]
    if "hired" not in reachable:
        problems.append("Hired can't be reached from Applied")
    return problems


def _check_forms_and_roles(
    definition: PipelineDefinition, form_keys: set[str], role_keys: set[str]
) -> list[str]:
    """form_key must exist in the form set and allowed_roles in the org's roles."""
    problems: list[str] = []
    for stage in definition.stages:
        if stage.form_key is not None and stage.form_key not in form_keys:
            problems.append(f"Stage '{stage.key}' uses unknown form '{stage.form_key}'")
        for role in stage.allowed_roles:
            if role not in role_keys:
                problems.append(f"Stage '{stage.key}' allows unknown role '{role}'")
    return problems


def _check_gates(definition: PipelineDefinition) -> list[str]:
    """A gate may only use forms belonging to its own or an earlier stage (list order)."""
    # First stage index that collects each form
    form_stage: dict[str, int] = {}
    for index, stage in enumerate(definition.stages):
        if stage.form_key is not None:
            form_stage.setdefault(stage.form_key, index)
    problems: list[str] = []
    for index, stage in enumerate(definition.stages):
        if stage.gate is None:
            continue
        for form in dict.fromkeys(gate_forms(stage.gate)):
            owner = form_stage.get(form)
            if owner is None:
                problems.append(
                    f"Gate on '{stage.key}' uses form '{form}' which belongs to no stage"
                )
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
