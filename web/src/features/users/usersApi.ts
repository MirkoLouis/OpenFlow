import { z } from "zod";
import { apiClient } from "../../lib/apiClient";
import { parseWith } from "../auth/authApi";

const scopeSchema = z.enum(["all", "assigned", "own"]);
const grantsSchema = z.record(z.string(), scopeSchema);

// Mirrors server MfaPolicy (server/openflow/core/mfa_policy.py).
const mfaPolicySchema = z.enum(["roles", "required", "not_required"]);

// Mirrors server ManagedUserOut (server/openflow/schemas/users.py).
const managedUserSchema = z.object({
    id: z.string(),
    username: z.string(),
    display_name: z.string(),
    email: z.string().nullable(),
    role_keys: z.array(z.string()),
    grants: grantsSchema,
    is_active: z.boolean(),
    password_expires_at: z.string().nullable(),
    mfa: z.enum(["on", "required", "off"]),
    mfa_policy: mfaPolicySchema,
    is_self: z.boolean(),
    can_manage: z.boolean(),
});

// Mirrors server PermissionAreaOut (server/openflow/schemas/roles.py).
const permissionAreaSchema = z.object({
    area: z.string(),
    permissions: z.array(
        z.object({
            key: z.string(),
            label: z.string(),
            description: z.string(),
            depends_on: z.array(z.string()),
        }),
    ),
});

// Mirrors server UserFormOptionsOut (server/openflow/schemas/users.py).
const formOptionsSchema = z.object({
    roles: z.array(
        z.object({
            key: z.string(),
            name: z.string(),
            grants: grantsSchema,
            assignable: z.boolean(),
            requires_mfa: z.boolean(),
        }),
    ),
    areas: z.array(permissionAreaSchema),
    mfa_enforced: z.boolean(),
});

// Mirrors server CreatedUserOut and TemporaryPasswordOut (server/openflow/schemas/users.py).
const temporaryPasswordSchema = z.object({ temporary_password: z.string() });
const createdUserSchema = temporaryPasswordSchema.extend({ user: managedUserSchema });

export type Scope = z.infer<typeof scopeSchema>;
export type MfaPolicy = z.infer<typeof mfaPolicySchema>;
export type Grants = z.infer<typeof grantsSchema>;
export type ManagedUser = z.infer<typeof managedUserSchema>;
export type PermissionArea = z.infer<typeof permissionAreaSchema>;
export type UserFormOptions = z.infer<typeof formOptionsSchema>;

export const USERS_KEY = ["users"] as const;
export const FORM_OPTIONS_KEY = ["user-form-options"] as const;

// Loads every user of the organization.
export async function fetchUsers(): Promise<ManagedUser[]> {
    return parseWith(z.array(managedUserSchema), await apiClient.get<unknown>("/api/users"));
}

// Loads the roles and permission areas of the user form.
export async function fetchFormOptions(): Promise<UserFormOptions> {
    const payload = await apiClient.get<unknown>("/api/users/form-options");
    return parseWith(formOptionsSchema, payload);
}

// Mirrors server UserCreate without the admin's password.
export interface UserProfile {
    username: string;
    display_name: string;
    email: string | null;
    role_keys: string[];
    mfa_policy: MfaPolicy;
}

// What a form was opened with; the server refuses the save when it has changed since.
export interface OpenedAccess {
    roleKeys: string[];
    mfaPolicy: MfaPolicy;
}

// Creates a user; the temporary password comes only in this answer.
export async function createUser(profile: UserProfile, password: string) {
    const payload = await apiClient.post<unknown>("/api/users", { ...profile, password });
    return parseWith(createdUserSchema, payload);
}

// Changes a user, unless their roles or MFA setting differ from what the form was opened with.
export async function updateUser(
    userId: string,
    profile: UserProfile,
    opened: OpenedAccess,
    password: string,
): Promise<ManagedUser> {
    const body = {
        ...profile,
        expected_role_keys: opened.roleKeys,
        expected_mfa_policy: opened.mfaPolicy,
        password,
    };
    return parseWith(managedUserSchema, await apiClient.put<unknown>(`/api/users/${userId}`, body));
}

// Signs the user out and returns their new temporary password, which comes only here.
export async function giveTemporaryPassword(userId: string, password: string): Promise<string> {
    const path = `/api/users/${userId}/temporary-password`;
    const payload = await apiClient.post<unknown>(path, { password });
    return parseWith(temporaryPasswordSchema, payload).temporary_password;
}

// Removes the user's authenticator and recovery codes and signs them out.
export async function resetMfa(userId: string, password: string): Promise<void> {
    await apiClient.post<void>(`/api/users/${userId}/reset-mfa`, { password });
}

// Turns a user off or on again.
export async function setUserActive(
    userId: string,
    active: boolean,
    password: string,
): Promise<void> {
    const action = active ? "reactivate" : "deactivate";
    await apiClient.post<void>(`/api/users/${userId}/${action}`, { password });
}
