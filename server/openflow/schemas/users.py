"""Request and response models of the user endpoints."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from openflow.schemas.auth import PasswordInput
from openflow.schemas.roles import PermissionAreaOut

# Only length caps here: the service answers blank or malformed values with their own codes.
TextInput = Annotated[str, StringConstraints(max_length=320)]
RoleKeys = Annotated[list[TextInput], Field(max_length=100)]
MfaState = Literal["on", "required", "off"]


class UserCreate(BaseModel):
    """Body of POST /api/users; `password` is the admin's own."""

    username: TextInput
    display_name: TextInput
    email: TextInput | None = None
    role_keys: RoleKeys
    password: PasswordInput


class UserUpdate(UserCreate):
    """Body of PUT /api/users/{id}."""

    # The roles the form was opened with.
    expected_role_keys: RoleKeys


class PasswordStepUpRequest(BaseModel):
    """Body of the actions on one user: the admin's own password."""

    password: PasswordInput


class TemporaryPasswordOut(BaseModel):
    """A new temporary password, shown only this once."""

    temporary_password: str


class ManagedUserOut(BaseModel):
    """A user of the caller's org, with what the caller may do with them."""

    id: UUID
    username: str
    display_name: str
    email: str | None
    role_keys: list[str]
    grants: dict[str, str]
    is_active: bool
    password_expires_at: datetime | None
    mfa: MfaState
    is_self: bool
    can_manage: bool


class CreatedUserOut(BaseModel):
    """A new user and the temporary password, shown only this once."""

    user: ManagedUserOut
    temporary_password: str


class RoleOptionOut(BaseModel):
    """A role in the user form and whether the caller may hand it out."""

    key: str
    name: str
    grants: dict[str, str]
    assignable: bool


class UserFormOptionsOut(BaseModel):
    """What the user form offers."""

    roles: list[RoleOptionOut]
    areas: list[PermissionAreaOut]
