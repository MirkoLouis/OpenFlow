import { ApiError } from "../../lib/apiClient";
import { ERROR_CODES } from "../../lib/apiErrors";
import { describeCodeError } from "../auth/signInErrors";

// What the form does with a failure: stay (and empty the wrong field), go back to the overview
// because it is out of date, or check who is signed in because this session's token is gone.
export type StepUpFailure =
    | { kind: "stay"; message: string; field: "password" | "code" | null }
    | { kind: "outdated" }
    | { kind: "signed-out" };

// Outcome for a failed password-and-code submission; the error code decides, not the status.
export function describeStepUpError(error: unknown): StepUpFailure {
    const code = error instanceof ApiError ? error.code : null;
    if (code === ERROR_CODES.authNotAuthenticated) return { kind: "signed-out" };
    if (code === ERROR_CODES.authMfaStateChanged || code === ERROR_CODES.authMfaRequired) {
        return { kind: "outdated" };
    }
    if (code === ERROR_CODES.authInvalidCredentials) {
        return { kind: "stay", message: "Wrong password.", field: "password" };
    }
    const { message } = describeCodeError(error);
    if (code === ERROR_CODES.authMfaInvalidCode) {
        // Typical right after signing in: the app still shows the code that was just used.
        const used = "If you just used this code, wait for the next one.";
        return { kind: "stay", message: `${message} ${used}`, field: "code" };
    }
    return { kind: "stay", message, field: null };
}
