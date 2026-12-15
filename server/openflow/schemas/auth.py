"""Request and response models of the authentication endpoints."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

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


class SignedInResponse(BaseModel):
    """A session was opened; the cookie is set and `me` says who signed in."""

    status: Literal["signed_in"] = "signed_in"
    me: MeResponse


class MfaCodeResponse(BaseModel):
    """The password was right; an authenticator code finishes the sign-in. Nothing else."""

    status: Literal["mfa_code"] = "mfa_code"


class MfaSetupResponse(BaseModel):
    """The password was right; the account must set up an authenticator app first."""

    status: Literal["mfa_setup"] = "mfa_setup"
    secret: str
    qr_data_uri: str


# What /api/auth/login answers, told apart by `status`.
LoginResponse = Annotated[
    SignedInResponse | MfaCodeResponse | MfaSetupResponse, Field(discriminator="status")
]

# A code is short even with spaces or dashes; the cap keeps hostile input small.
CodeInput = Annotated[str, StringConstraints(min_length=1, max_length=64)]


class CodeRequest(BaseModel):
    """The code typed on the second step of sign-in."""

    code: CodeInput


class SetupResponse(BaseModel):
    """A confirmed setup: who signed in and the recovery codes, shown only this once."""

    me: MeResponse
    recovery_codes: list[str]
