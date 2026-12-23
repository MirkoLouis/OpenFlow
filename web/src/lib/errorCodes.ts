// Error codes the UI switches on. Server codes follow server/openflow/core/error_catalog.py
// (dotted <area>.<name>); the two client-side codes are raised by apiClient itself.
// Re-exported from apiErrors.ts; lives apart so apiClient can use it without an import cycle.
export const ERROR_CODES = {
    authInvalidCredentials: "auth.invalid_credentials",
    authNotAuthenticated: "auth.not_authenticated",
    authTooManyAttempts: "auth.too_many_attempts",
    authMfaInvalidCode: "auth.mfa_invalid_code",
    authMfaLocked: "auth.mfa_locked",
    authMfaEnrollmentExpired: "auth.mfa_enrollment_expired",
    authMfaStateChanged: "auth.mfa_state_changed",
    authMfaRequired: "auth.mfa_required",
    authLoginChallengeInvalid: "auth.login_challenge_invalid",
    authzMissingPermission: "authz.missing_permission",
    requestValidationError: "request.validation_error",
    userPasswordUnchanged: "user.password_unchanged",
    backgroundJobNotDead: "background_job.not_dead",
    moveGateFailed: "move.gate_failed",
    moveVersionConflict: "move.version_conflict",
    resourceNotFound: "resource.not_found",
    submissionInvalid: "submission.invalid",
    // Client-side only: no usable server error body, or the request never reached the server.
    unknown: "unknown_error",
    network: "network_error",
} as const;
