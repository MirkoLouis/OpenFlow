import type { Grants, ManagedUser, MfaPolicy, Scope, UserProfile } from "./usersApi";

// What the user form holds while it is being typed.
export interface UserFormValues {
    displayName: string;
    username: string;
    email: string;
    roleKeys: string[];
    mfaPolicy: MfaPolicy;
}

export type AccountField = "displayName" | "username" | "email";

// What is wrong with the form, and where.
export interface FormError {
    field: AccountField | "roles";
    message: string;
}

export const EMPTY_FORM: UserFormValues = {
    displayName: "",
    username: "",
    email: "",
    roleKeys: [],
    mfaPolicy: "roles",
};

// Mirrors server SCOPE_RANK (server/openflow/core/authz.py): higher means wider.
const SCOPE_RANK: Record<Scope, number> = { own: 0, assigned: 1, all: 2 };

// The privileges of several roles together, the widest scope winning, as combine_grants does.
export function combineGrants(roleGrants: Grants[]): Grants {
    const combined: Grants = {};
    for (const [key, scope] of roleGrants.flatMap((grants) => Object.entries(grants))) {
        const current = combined[key];
        // Keep the widest scope seen so far.
        if (!current || SCOPE_RANK[scope] > SCOPE_RANK[current]) combined[key] = scope;
    }
    return combined;
}

// The form filled with a user's current values.
export function formFromUser(user: ManagedUser): UserFormValues {
    return {
        displayName: user.display_name,
        username: user.username,
        email: user.email ?? "",
        roleKeys: user.role_keys,
        mfaPolicy: user.mfa_policy,
    };
}

// The values as they are sent: trimmed as the server does, an empty email address as null.
export function profileFromForm(values: UserFormValues): UserProfile {
    return {
        username: values.username.trim(),
        display_name: values.displayName.trim(),
        email: values.email.trim() || null,
        role_keys: values.roleKeys,
        mfa_policy: values.mfaPolicy,
    };
}

// The first empty account field; every other rule is the server's.
export function checkAccount(values: UserFormValues): FormError | null {
    if (!values.displayName.trim()) return { field: "displayName", message: "Enter a name." };
    if (!values.username.trim()) return { field: "username", message: "Enter a username." };
    return null;
}

// The error of a form without a role.
export function checkRoles(values: UserFormValues): FormError | null {
    if (values.roleKeys.length > 0) return null;
    return { field: "roles", message: "Choose at least one role." };
}
