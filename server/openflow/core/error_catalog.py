"""The error catalog: every error code the app can raise, declared once as an ErrorSpec."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal

ErrorKind = Literal[
    "validation", "not_found", "permission", "conflict", "internal", "dependency", "rate_limited"
]

# Dotted <area>.<name>, lower snake case on both sides.
CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
# Kinds whose errors are worth retrying unless the spec says otherwise.
RETRYABLE_KINDS = frozenset({"dependency", "rate_limited"})
# The areas (spec.module values) errors belong to; a new area is declared here first.
AREAS = frozenset(
    {
        "application",
        "auth",
        "authz",
        "background_job",
        "board",
        "candidate",
        "config",
        "demo",
        "dependency",
        "document",
        "email",
        "http",
        "internal",
        "job",
        "move",
        "notification",
        "org",
        "pipeline",
        "reminder",
        "request",
        "resource",
        "role",
        "submission",
        "user",
    }
)


@dataclass(frozen=True)
class ErrorSpec:
    """One registered error: stable code, kind, HTTP status, default message, owning module."""

    code: str
    kind: ErrorKind
    http_status: int
    message: str
    module: str
    retryable: bool | None = None

    def __post_init__(self) -> None:
        """Validate the code pattern and resolve retryable from the kind when unset."""
        if not CODE_PATTERN.fullmatch(self.code):
            raise ValueError(f"error code must look like 'area.name': {self.code!r}")
        # Frozen dataclass: write the resolved value through object.__setattr__.
        if self.retryable is None:
            object.__setattr__(self, "retryable", self.kind in RETRYABLE_KINDS)


def build_catalog(candidates: Iterable[Any]) -> Mapping[str, ErrorSpec]:
    """Index the ErrorSpec instances by code; a duplicate code raises."""
    catalog: dict[str, ErrorSpec] = {}
    # Non-spec values (imports, helpers) are skipped.
    for candidate in candidates:
        if not isinstance(candidate, ErrorSpec):
            continue
        if candidate.code in catalog:
            raise ValueError(f"duplicate error code: {candidate.code}")
        catalog[candidate.code] = candidate
    return MappingProxyType(catalog)


# --- authentication and authorization ---
AUTH_NOT_AUTHENTICATED = ErrorSpec(
    "auth.not_authenticated", "permission", 401, "Authentication required", "auth"
)
AUTH_INVALID_CREDENTIALS = ErrorSpec(
    "auth.invalid_credentials", "permission", 401, "Invalid username or password", "auth"
)
AUTH_TOO_MANY_ATTEMPTS = ErrorSpec(
    "auth.too_many_attempts",
    "rate_limited",
    429,
    "Too many failed attempts, try again later",
    "auth",
)
AUTH_MFA_SECRET_UNREADABLE = ErrorSpec(
    "auth.mfa_secret_unreadable",
    "internal",
    500,
    "The authenticator secret could not be read",
    "auth",
)
AUTH_MFA_INVALID_CODE = ErrorSpec(
    "auth.mfa_invalid_code", "permission", 401, "That code did not work", "auth"
)
AUTH_MFA_LOCKED = ErrorSpec(
    "auth.mfa_locked",
    "rate_limited",
    429,
    "Too many wrong codes, try again later",
    "auth",
)
AUTH_LOGIN_CHALLENGE_INVALID = ErrorSpec(
    "auth.login_challenge_invalid",
    "permission",
    401,
    "Your sign-in timed out, enter your password again",
    "auth",
)
AUTH_MFA_ENROLLMENT_EXPIRED = ErrorSpec(
    "auth.mfa_enrollment_expired",
    "conflict",
    409,
    "This setup timed out or had too many wrong codes, start again",
    "auth",
)
AUTH_MFA_STATE_CHANGED = ErrorSpec(
    "auth.mfa_state_changed",
    "conflict",
    409,
    "Your sign-in settings have changed, reload the page",
    "auth",
)
AUTH_MFA_REQUIRED = ErrorSpec(
    "auth.mfa_required", "conflict", 409, "Your account needs multi-factor sign-in", "auth"
)
AUTH_USER_NOT_FOUND = ErrorSpec(
    "auth.user_not_found", "not_found", 404, "No user has this username", "auth"
)
AUTHZ_MISSING_PERMISSION = ErrorSpec(
    "authz.missing_permission", "permission", 403, "You do not have permission to do this", "authz"
)
AUTHZ_OUT_OF_SCOPE = ErrorSpec(
    "authz.out_of_scope", "permission", 403, "This resource is outside your scope", "authz"
)
AUTHZ_STAGE_ROLE_NOT_ALLOWED = ErrorSpec(
    "authz.stage_role_not_allowed",
    "permission",
    403,
    "Your role may not do this at this stage",
    "authz",
)
AUTHZ_UNKNOWN_PERMISSION_KEY = ErrorSpec(
    "authz.unknown_permission_key", "internal", 500, "Unknown permission key", "authz"
)

# --- requests and generic resources ---
REQUEST_BAD_ORIGIN = ErrorSpec(
    "request.bad_origin", "permission", 403, "Request origin is not allowed", "request"
)
REQUEST_VALIDATION_ERROR = ErrorSpec(
    "request.validation_error", "validation", 422, "Request validation failed", "request"
)
RESOURCE_NOT_FOUND = ErrorSpec("resource.not_found", "not_found", 404, "Not found", "resource")

# --- moving applications ---
MOVE_GATE_FAILED = ErrorSpec(
    "move.gate_failed", "validation", 422, "The gate for this stage is not satisfied", "move"
)
MOVE_VERSION_CONFLICT = ErrorSpec(
    "move.version_conflict", "conflict", 409, "The application was changed by someone else", "move"
)
MOVE_TRANSITION_NOT_ALLOWED = ErrorSpec(
    "move.transition_not_allowed",
    "validation",
    422,
    "This move is not allowed from the current stage",
    "move",
)
MOVE_OVERRIDE_REASON_REQUIRED = ErrorSpec(
    "move.override_reason_required",
    "validation",
    422,
    "Overriding a failed gate needs a reason",
    "move",
)
MOVE_REASON_REQUIRED = ErrorSpec(
    "move.reason_required", "validation", 422, "Rejecting an application needs a reason", "move"
)

# --- form submissions ---
SUBMISSION_INVALID = ErrorSpec(
    "submission.invalid", "validation", 422, "The submission does not match the form", "submission"
)
SUBMISSION_STAGE_HAS_NO_FORM = ErrorSpec(
    "submission.stage_has_no_form",
    "validation",
    422,
    "This stage has no form to submit",
    "submission",
)
SUBMISSION_STAGE_NOT_CURRENT = ErrorSpec(
    "submission.stage_not_current",
    "validation",
    422,
    "Forms can only be submitted for the current stage",
    "submission",
)

# --- jobs, applications, candidates ---
JOB_UNKNOWN_PIPELINE_VERSION = ErrorSpec(
    "job.unknown_pipeline_version", "validation", 422, "The pipeline version does not exist", "job"
)
JOB_INVALID_STATUS_TRANSITION = ErrorSpec(
    "job.invalid_status_transition",
    "validation",
    422,
    "This job status change is not allowed",
    "job",
)
JOB_INVALID_SCHEDULE = ErrorSpec(
    "job.invalid_schedule", "validation", 422, "closes_at must not be before opens_at", "job"
)
JOB_UNKNOWN_USERS = ErrorSpec(
    "job.unknown_users", "validation", 422, "Some users do not exist in this organization", "job"
)
APPLICATION_JOB_NOT_OPEN = ErrorSpec(
    "application.job_not_open", "validation", 422, "Applications need an open job", "application"
)
APPLICATION_DUPLICATE = ErrorSpec(
    "application.duplicate",
    "conflict",
    409,
    "This candidate already applied to this job",
    "application",
)
CANDIDATE_DUPLICATE = ErrorSpec(
    "candidate.duplicate",
    "conflict",
    409,
    "A candidate with this email already exists",
    "candidate",
)

# --- roles, organizations, demo data, pipelines ---
ROLE_LAST_OWNER = ErrorSpec(
    "role.last_owner",
    "conflict",
    409,
    "An organization must keep at least one active owner",
    "role",
)
ROLE_SELF_LOCKOUT = ErrorSpec(
    "role.self_lockout",
    "conflict",
    409,
    "You cannot remove your own ability to manage roles",
    "role",
)
ORG_INVALID_NAME = ErrorSpec(
    "org.invalid_name", "validation", 422, "Organization name must not be empty", "org"
)
ORG_INVALID_SLUG = ErrorSpec(
    "org.invalid_slug",
    "validation",
    422,
    "Slug must be lowercase letters, digits and single hyphens (max 63 characters)",
    "org",
)
ORG_PASSWORD_TOO_SHORT = ErrorSpec(
    "org.password_too_short", "validation", 422, "Password is too short", "org"
)
ORG_SLUG_TAKEN = ErrorSpec(
    "org.slug_taken", "conflict", 409, "That organization slug is already taken", "org"
)
USER_INVALID_USERNAME = ErrorSpec(
    "user.invalid_username",
    "validation",
    422,
    "Username must be 3 to 64 letters, digits or . _ - @",
    "user",
)
USER_INVALID_EMAIL = ErrorSpec(
    "user.invalid_email", "validation", 422, "Email address is not valid", "user"
)
USER_USERNAME_TAKEN = ErrorSpec(
    "user.username_taken", "conflict", 409, "That username is already taken", "user"
)
USER_PASSWORD_UNCHANGED = ErrorSpec(
    "user.password_unchanged",
    "validation",
    422,
    "Choose a password that differs from the temporary one",
    "user",
)
USER_INVALID_NAME = ErrorSpec(
    "user.invalid_name", "validation", 422, "Name must not be empty", "user"
)
USER_ROLE_REQUIRED = ErrorSpec(
    "user.role_required", "validation", 422, "Choose at least one role", "user"
)
USER_ROLE_NOT_ASSIGNABLE = ErrorSpec(
    "user.role_not_assignable",
    "permission",
    403,
    "You can only assign roles within your own permissions",
    "user",
)
USER_NOT_MANAGEABLE = ErrorSpec(
    "user.not_manageable",
    "permission",
    403,
    "This user has permissions that you do not have",
    "user",
)
USER_OWN_ACCOUNT = ErrorSpec(
    "user.own_account",
    "conflict",
    409,
    "You cannot do this to your own account, ask another administrator",
    "user",
)
USER_CHANGED = ErrorSpec(
    "user.changed", "conflict", 409, "This user was changed meanwhile, reload the page", "user"
)
DEMO_EXISTS = ErrorSpec(
    "demo.exists", "conflict", 409, "Demo data already exists; seed-demo only runs once", "demo"
)
PIPELINE_SEED_INVALID = ErrorSpec(
    "pipeline.seed_invalid", "internal", 500, "A shipped pipeline seed is invalid", "pipeline"
)

# --- board ---
# A data problem (an application filed under a stage its pinned pipeline lacks): the request
# still succeeds, the card is skipped and this is logged.
BOARD_UNKNOWN_STAGE = ErrorSpec(
    "board.unknown_stage",
    "internal",
    500,
    "An application sits on a stage its pipeline does not define",
    "board",
)

# --- background jobs ---
BACKGROUND_JOB_NOT_DEAD = ErrorSpec(
    "background_job.not_dead",
    "conflict",
    409,
    "Only dead jobs can be retried",
    "background_job",
)
# Recorded on the job by the claim function when a worker lets its lease run out.
BACKGROUND_JOB_LEASE_EXPIRED = ErrorSpec(
    "background_job.lease_expired",
    "internal",
    500,
    "The worker stopped before finishing the job",
    "background_job",
    retryable=True,
)
BACKGROUND_JOB_LEASE_LOST = ErrorSpec(
    "background_job.lease_lost",
    "conflict",
    409,
    "The job lease was taken over by another worker",
    "background_job",
)
# Raised by the test-only HTTP sink handler used by the kill-test.
DEPENDENCY_TEST_SINK_FAILED = ErrorSpec(
    "dependency.test_sink_failed",
    "dependency",
    502,
    "The test sink did not acknowledge",
    "dependency",
)

# --- email ---
EMAIL_NO_RECIPIENT = ErrorSpec(
    "email.no_recipient",
    "validation",
    422,
    "The candidate has no email address to send to",
    "email",
)
EMAIL_TEMPLATE_MISSING = ErrorSpec(
    "email.template_missing",
    "internal",
    500,
    "The email template does not exist for this pipeline version",
    "email",
)
EMAIL_TEMPLATE_ERROR = ErrorSpec(
    "email.template_error",
    "internal",
    500,
    "The email template could not be rendered",
    "email",
)
# The address is never echoed: it is untrusted input and personal data.
EMAIL_INVALID_RECIPIENT = ErrorSpec(
    "email.invalid_recipient",
    "validation",
    422,
    "The recipient address is not valid",
    "email",
)
DEPENDENCY_SMTP_UNAVAILABLE = ErrorSpec(
    "dependency.smtp_unavailable",
    "dependency",
    503,
    "The SMTP server is unavailable",
    "dependency",
)
# The server refused the message itself, so a retry would be refused again.
DEPENDENCY_SMTP_REJECTED = ErrorSpec(
    "dependency.smtp_rejected",
    "dependency",
    502,
    "The SMTP server rejected the message",
    "dependency",
    retryable=False,
)
DEPENDENCY_EMAIL_API_UNAVAILABLE = ErrorSpec(
    "dependency.email_api_unavailable",
    "dependency",
    503,
    "The email API is unavailable",
    "dependency",
)
DEPENDENCY_EMAIL_API_TIMEOUT = ErrorSpec(
    "dependency.email_api_timeout",
    "dependency",
    504,
    "The email API did not answer in time",
    "dependency",
)

# --- documents ---
DOCUMENT_TEMPLATE_MISSING = ErrorSpec(
    "document.template_missing",
    "internal",
    500,
    "The document template does not exist for this pipeline version",
    "document",
)
DOCUMENT_TEMPLATE_ERROR = ErrorSpec(
    "document.template_error",
    "internal",
    500,
    "The document template could not be rendered",
    "document",
)
DOCUMENT_FILE_MISSING = ErrorSpec(
    "document.file_missing", "internal", 500, "The document file is missing", "document"
)
DEPENDENCY_LIBREOFFICE_FAILED = ErrorSpec(
    "dependency.libreoffice_failed",
    "dependency",
    503,
    "The document converter failed",
    "dependency",
)
DEPENDENCY_FILE_STORAGE_FAILED = ErrorSpec(
    "dependency.file_storage_failed",
    "dependency",
    503,
    "The document file could not be stored",
    "dependency",
)

# --- notifications (recorded as notes on succeeded attempts, never raised) ---
NOTIFICATION_NO_RECIPIENTS = ErrorSpec(
    "notification.no_recipients",
    "not_found",
    404,
    "Nobody with the role or permission has this application in scope",
    "notification",
)
REMINDER_STALE = ErrorSpec(
    "reminder.stale",
    "conflict",
    409,
    "The application left the stage before the reminder was due",
    "reminder",
)

# --- infrastructure ---
CONFIG_MISSING_SETTING = ErrorSpec(
    "config.missing_setting", "internal", 500, "A required setting is missing", "config"
)
INTERNAL_UNEXPECTED = ErrorSpec(
    "internal.unexpected", "internal", 500, "Internal server error", "internal"
)
DEPENDENCY_DATABASE_UNAVAILABLE = ErrorSpec(
    "dependency.database_unavailable", "dependency", 503, "Database unavailable", "dependency"
)

# 503 for both: the request may succeed unchanged when retried.
DEPENDENCY_DATABASE_CONFLICT = ErrorSpec(
    "dependency.database_conflict",
    "dependency",
    503,
    "The database rolled the request back (deadlock or serialization failure)",
    "dependency",
)
DEPENDENCY_DATABASE_TIMEOUT = ErrorSpec(
    "dependency.database_timeout",
    "dependency",
    503,
    "The database did not answer in time",
    "dependency",
)

# --- plain HTTP status errors raised by Starlette/FastAPI themselves ---
HTTP_BAD_REQUEST = ErrorSpec("http.bad_request", "validation", 400, "Bad request", "http")
HTTP_UNAUTHORIZED = ErrorSpec("http.unauthorized", "permission", 401, "Unauthorized", "http")
HTTP_FORBIDDEN = ErrorSpec("http.forbidden", "permission", 403, "Forbidden", "http")
HTTP_NOT_FOUND = ErrorSpec("http.not_found", "not_found", 404, "Not found", "http")
HTTP_METHOD_NOT_ALLOWED = ErrorSpec(
    "http.method_not_allowed", "validation", 405, "Method not allowed", "http"
)
HTTP_CONFLICT = ErrorSpec("http.conflict", "conflict", 409, "Conflict", "http")
HTTP_PAYLOAD_TOO_LARGE = ErrorSpec(
    "http.payload_too_large", "validation", 413, "Payload too large", "http"
)
HTTP_UNSUPPORTED_MEDIA_TYPE = ErrorSpec(
    "http.unsupported_media_type", "validation", 415, "Unsupported media type", "http"
)
HTTP_VALIDATION_ERROR = ErrorSpec(
    "http.validation_error", "validation", 422, "Validation failed", "http"
)
HTTP_TOO_MANY_REQUESTS = ErrorSpec(
    "http.too_many_requests", "rate_limited", 429, "Too many requests", "http"
)
# Fallbacks for statuses without a spec of their own; the handler keeps the real status.
HTTP_ERROR = ErrorSpec("http.error", "validation", 400, "HTTP error", "http")
HTTP_SERVER_ERROR = ErrorSpec("http.server_error", "internal", 500, "HTTP server error", "http")

CATALOG: Mapping[str, ErrorSpec] = build_catalog(list(globals().values()))
