"""Request and response models of the authentication endpoints."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, StringConstraints

# Email is trimmed and must not be blank; the password is taken verbatim.
EmailInput = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)]
PasswordInput = Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class LoginRequest(BaseModel):
    """Credentials posted to /api/auth/login."""

    email: EmailInput
    password: PasswordInput


class UserOut(BaseModel):
    """The logged-in user's public fields."""

    id: UUID
    email: str
    display_name: str


class OrgOut(BaseModel):
    """The user's organization."""

    id: UUID
    name: str
    slug: str


class MeResponse(BaseModel):
    """Who is logged in: user, org, role keys and the scope of every granted permission."""

    user: UserOut
    org: OrgOut
    roles: list[str]
    permissions: dict[str, str]
