"""Request and response models of the move endpoint."""

from uuid import UUID

from pydantic import BaseModel


class MoveRequest(BaseModel):
    """Body of POST /api/applications/{id}/moves."""

    to_stage: str
    expected_version: int
    reason: str | None = None
    override_gate: bool = False


class MoveResult(BaseModel):
    """Outcome of a successful move."""

    application_id: UUID
    from_stage: str
    to_stage: str
    version: int
    gate_overridden: bool


class AllowedMove(BaseModel):
    """One move the UI may offer: target, label, reason requirement and gate state."""

    to_stage: str
    name: str
    requires_reason: bool
    # None when the target is not a forward move or the current stage has no gate.
    gate_ok: bool | None
