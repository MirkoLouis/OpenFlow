"""Response models of the role and permission catalog endpoints."""

from uuid import UUID

from pydantic import BaseModel


class RoleOut(BaseModel):
    """A role of the caller's org with its grants (permission key -> scope)."""

    id: UUID
    key: str
    name: str
    preset_key: str | None
    is_locked: bool
    grants: dict[str, str]


class PermissionOut(BaseModel):
    """One registry permission."""

    key: str
    label: str
    description: str
    depends_on: list[str]


class PermissionAreaOut(BaseModel):
    """The permissions of one UI area, in registry order."""

    area: str
    permissions: list[PermissionOut]
