import { ApiError } from "../../lib/apiClient";
import { ERROR_CODES } from "../../lib/apiErrors";
import { asRecord } from "../../lib/asRecord";
import type { AccountField, FormError } from "./userForm";

// Where a failed change to a user leads. "password" stays with the password form, which also
// deals with an ended session; "lost" means it is unknown whether the change happened.
export type UserFailure =
    | { kind: "password" }
    | { kind: "form"; error: FormError }
    | { kind: "changed" }
    | { kind: "refused"; message: string }
    | { kind: "lost"; message: string };

export const USER_MISSING_MESSAGE = "This user does not exist.";
export const USER_CHANGED_MESSAGE =
    "Someone else changed this user. Check the roles and the MFA setting and save again.";
const LOST_MESSAGE =
    "It is not known whether this worked. Check the users list before you try again.";

// The codes that belong to a field of the form, with what to say there.
const FORM_ERRORS: Record<string, FormError> = {
    [ERROR_CODES.userInvalidName]: { field: "displayName", message: "Enter a name." },
    [ERROR_CODES.userInvalidUsername]: {
        field: "username",
        message: "Use 3 to 64 letters, digits or . _ - @.",
    },
    [ERROR_CODES.userUsernameTaken]: {
        field: "username",
        message: "That username is already taken.",
    },
    [ERROR_CODES.userInvalidEmail]: { field: "email", message: "Enter a valid email address." },
    [ERROR_CODES.userRoleRequired]: { field: "roles", message: "Choose at least one role." },
    [ERROR_CODES.userRoleNotAssignable]: {
        field: "roles",
        message: "You can only assign roles within your own permissions.",
    },
    [ERROR_CODES.roleLastOwner]: {
        field: "roles",
        message: "An organization must keep at least one active owner.",
    },
};

// The refusals that no field can correct.
const REFUSALS: Record<string, string> = {
    [ERROR_CODES.userNotManageable]: "This user has privileges that you do not have.",
    [ERROR_CODES.userOwnAccount]:
        "You cannot do this to your own account. Ask another administrator.",
    [ERROR_CODES.authzMissingPermission]: "You do not have permission to do this.",
    [ERROR_CODES.resourceNotFound]: USER_MISSING_MESSAGE,
};

// The names the server gives the form's fields.
const SERVER_FIELDS: Record<string, AccountField> = {
    display_name: "displayName",
    username: "username",
    email: "email",
};

// The field the server found too long, if that is what a validation error says.
function tooLongField(error: ApiError): AccountField | null {
    const entries = asRecord(error.details)?.errors;
    if (!Array.isArray(entries)) return null;
    for (const entry of entries) {
        const { type, loc } = asRecord(entry) ?? {};
        if (type !== "string_too_long" || !Array.isArray(loc)) continue;
        const field = SERVER_FIELDS[String(loc[1])];
        if (field) return field;
    }
    return null;
}

// Whether the request may or may not have taken effect: no answer, none that can be read,
// or a server fault.
function answerWasLost(error: ApiError): boolean {
    return (
        error.code === ERROR_CODES.network ||
        error.code === ERROR_CODES.unknown ||
        error.status >= 500
    );
}

// Outcome for a failed change to a user; the error code decides, not the status.
export function describeUserError(error: unknown): UserFailure {
    // Neither says anything about the change, so the password form reports them.
    if (!(error instanceof ApiError) || error.status === 429) return { kind: "password" };
    if (answerWasLost(error)) return { kind: "lost", message: LOST_MESSAGE };
    if (error.code === ERROR_CODES.userChanged) return { kind: "changed" };
    const formError = FORM_ERRORS[error.code];
    if (formError) return { kind: "form", error: formError };
    const refusal = REFUSALS[error.code];
    if (refusal) return { kind: "refused", message: refusal };
    const field = tooLongField(error);
    if (field) return { kind: "form", error: { field, message: "This is too long." } };
    return { kind: "password" };
}
