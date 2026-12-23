import { z } from "zod";
import { apiClient } from "../../lib/apiClient";
import { parseWith } from "../auth/authApi";

const scopeSchema = z.enum(["all", "assigned", "own"]);
const grantsSchema = z.record(z.string(), scopeSchema);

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
        }),
    ),
    areas: z.array(permissionAreaSchema),
});

export type Scope = z.infer<typeof scopeSchema>;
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
