import { ApiError } from "./apiClient";
import { asRecord } from "./asRecord";
import { ERROR_CODES } from "./errorCodes";

export { ERROR_CODES };

// True when the error is an ApiError with the given code.
export function hasErrorCode(error: unknown, code: string): boolean {
    return error instanceof ApiError && error.code === code;
}

// Message to show for a failed call: the server's message for API errors, else the fallback.
export function errorMessage(error: unknown, fallback: string): string {
    if (error instanceof ApiError && error.code !== ERROR_CODES.unknown) return error.message;
    return fallback;
}

// Reads details.reasons (move.gate_failed) as a list of strings.
export function gateFailureReasons(error: unknown): string[] {
    if (!(error instanceof ApiError)) return [];
    const reasons = asRecord(error.details)?.reasons;
    if (!Array.isArray(reasons)) return [];
    return reasons.filter((reason): reason is string => typeof reason === "string");
}

// Reads details.fields (submission.invalid) as [{path, message}].
export function fieldErrors(error: unknown): { path: string; message: string }[] {
    if (!(error instanceof ApiError)) return [];
    const fields = asRecord(error.details)?.fields;
    if (!Array.isArray(fields)) return [];
    const result: { path: string; message: string }[] = [];
    // Keep only well-formed entries.
    for (const item of fields) {
        const entry = asRecord(item);
        if (typeof entry?.path === "string" && typeof entry.message === "string") {
            result.push({ path: entry.path, message: entry.message });
        }
    }
    return result;
}
