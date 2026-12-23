import { ApiError } from "../../lib/apiClient";
import { ERROR_CODES, hasErrorCode } from "../../lib/apiErrors";
import { PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH } from "./authApi";

export const PASSWORD_LENGTH_MESSAGE = `At least ${PASSWORD_MIN_LENGTH} characters.`;
export const PASSWORD_TOO_LONG_MESSAGE = `At most ${PASSWORD_MAX_LENGTH} characters.`;
export const TIMED_OUT_MESSAGE = "Your sign-in timed out. Enter your password again.";
const GENERIC_MESSAGE = "Something went wrong. Please try again.";

// What the code and setup steps do with a failure: the text, and whether to go back to the password.
export interface CodeFailure {
    message: string;
    restart: boolean;
}

// " in N minutes" (rounded up) for a Retry-After in seconds, or "" without a usable one.
export function formatRetryDelay(seconds: number | undefined): string {
    if (seconds === undefined || !Number.isFinite(seconds) || seconds <= 0) return "";
    const minutes = Math.ceil(seconds / 60);
    return ` in ${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
}

// The seconds the server asked to wait, if the error carries them.
function retryAfter(error: unknown): number | undefined {
    return error instanceof ApiError ? error.retryAfterSeconds : undefined;
}

// A sentence ending in "Try again later." or "Try again in N minutes."
function tryAgain(prefix: string, error: unknown): string {
    const delay = formatRetryDelay(retryAfter(error));
    return `${prefix} Try again${delay || " later"}.`;
}

// Message for a failed password submission; the code tells wrong credentials from the rest.
export function describePasswordError(error: unknown): string {
    if (!(error instanceof ApiError)) return GENERIC_MESSAGE;
    if (error.code === ERROR_CODES.authInvalidCredentials) return "Wrong username or password.";
    // Any 429 is rate limiting, whatever code the server attaches.
    if (error.status === 429) return tryAgain("Too many attempts.", error);
    return GENERIC_MESSAGE;
}

// Outcome for a failed new password; `refused` means the server rejected the password itself.
export function describeNewPasswordError(error: unknown): CodeFailure & { refused: boolean } {
    const keep = (message: string) => ({ message, restart: false, refused: true });
    if (hasErrorCode(error, ERROR_CODES.requestValidationError)) {
        return keep(PASSWORD_LENGTH_MESSAGE);
    }
    if (hasErrorCode(error, ERROR_CODES.userPasswordUnchanged)) {
        return keep("Choose a password that differs from the temporary one.");
    }
    if (hasErrorCode(error, ERROR_CODES.authLoginChallengeInvalid)) {
        return { message: TIMED_OUT_MESSAGE, restart: true, refused: false };
    }
    // Invalid credentials here means the temporary password expired; it reads like a wrong one.
    const restart = hasErrorCode(error, ERROR_CODES.authInvalidCredentials);
    return { message: describePasswordError(error), restart, refused: false };
}

// Outcome for a failed code or setup submission. 401 and 429 each mean several things here, so
// the error code decides, never the status alone.
export function describeCodeError(error: unknown): CodeFailure {
    if (!(error instanceof ApiError)) return { message: GENERIC_MESSAGE, restart: false };
    if (error.code === ERROR_CODES.authLoginChallengeInvalid) {
        return { message: TIMED_OUT_MESSAGE, restart: true };
    }
    if (error.code === ERROR_CODES.authMfaEnrollmentExpired) {
        return {
            message: "The setup timed out or had too many wrong codes. Start again.",
            restart: true,
        };
    }
    if (error.code === ERROR_CODES.authMfaInvalidCode) {
        return {
            message:
                "That code did not work. Check that your phone's clock is right, and try the newest code.",
            restart: false,
        };
    }
    if (error.code === ERROR_CODES.authMfaLocked) {
        return { message: tryAgain("Too many wrong codes.", error), restart: false };
    }
    if (error.status === 429) {
        return { message: tryAgain("Too many attempts.", error), restart: false };
    }
    return { message: GENERIC_MESSAGE, restart: false };
}
