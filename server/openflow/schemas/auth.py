"""Request and response models of the authentication endpoints."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StrictBool, StringConstraints

from openflow.core.security import PASSWORD_MIN_LENGTH

# Trimmed and not blank. The format is not checked: names from before the username rules may
# break them. The password is taken verbatim.
UsernameInput = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)
]
PasswordInput = Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class LoginRequest(BaseModel):
    """Credentials posted to /api/auth/login."""

    username: UsernameInput
    password: PasswordInput


class NewPasswordRequest(BaseModel):
    """The password a user chooses to replace a temporary one."""

    new_password: Annotated[str, StringConstraints(min_length=PASSWORD_MIN_LENGTH, max_length=1024)]


class MfaChoiceRequest(BaseModel):
    """The first owner's answer: whether their own account requires MFA."""

    required: StrictBool


class UserOut(BaseModel):
    """The logged-in user's public fields."""

    id: UUID
    username: str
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


class NewPasswordResponse(BaseModel):
    """The password was right but temporary; the user must choose their own."""

    status: Literal["new_password"] = "new_password"


class MfaChoiceResponse(BaseModel):
    """The password was right; the first owner must decide whether they need MFA."""

    status: Literal["mfa_choice"] = "mfa_choice"


# What the password, new password and MFA choice steps answer, told apart by `status`.
LoginResponse = Annotated[
    SignedInResponse | MfaCodeResponse | MfaSetupResponse | NewPasswordResponse | MfaChoiceResponse,
    Field(discriminator="status"),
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


class MfaStatusResponse(BaseModel):
    """What the account page shows about the user's own multi-factor sign-in."""

    enabled: bool
    required: bool
    recovery_codes_left: int


class EnrollmentRequest(BaseModel):
    """Start a setup; the code is needed when it replaces an authenticator."""

    password: PasswordInput
    code: CodeInput | None = None


class EnrollmentResponse(BaseModel):
    """The new key, not active until a code confirms it."""

    secret: str
    qr_data_uri: str


class StepUpRequest(BaseModel):
    """The password and a code, asked for again before a sensitive change."""

    password: PasswordInput
    code: CodeInput


class RecoveryCodesResponse(BaseModel):
    """Fresh recovery codes, shown only this once."""

    recovery_codes: list[str]
