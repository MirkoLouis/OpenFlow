import type { QueryClient } from "@tanstack/react-query";
import { act, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { appRoutes } from "../../routes/router";
import { renderWithProviders } from "../../test/renderWithProviders";
import { stubApi, type Reply } from "../../test/stubApi";
import { startSession } from "../auth/useSwitchUser";

export const ME = "GET /api/auth/me";
export const USERS = "GET /api/users";
export const OPTIONS = "GET /api/users/form-options";
export const CREATE = "POST /api/users";
export const ADMIN_PASSWORD = "admin-pw-never-kept";
export const TEMPORARY_PASSWORD = "mango-river-42";
export const ALL_PERMISSIONS = ["user.view", "user.invite", "user.deactivate", "role.manage"];

// A /me body holding the given permission keys.
export const meBody = (permissions: string[], displayName = "Ada Cruz") => ({
    user: { id: "u-ada", username: "ada", display_name: displayName },
    org: { id: "o1", name: "Acme", slug: "acme" },
    roles: ["hr_admin"],
    permissions: Object.fromEntries(permissions.map((key) => [key, "all"])),
});

// One catalog permission.
const permission = (key: string, label: string) => ({
    key,
    label,
    description: label,
    depends_on: [],
});

// Shown as requiring MFA when followed.
const MFA_ROLES = ["owner", "recruiter"];

// One role of the form; assignable unless said otherwise.
const role = (key: string, name: string, grants: Record<string, string>, assignable = true) => ({
    key,
    name,
    grants,
    assignable,
    requires_mfa: MFA_ROLES.includes(key),
});

export const formOptions = {
    roles: [
        role("owner", "Owner", { "candidate.export": "all" }, false),
        role("recruiter", "Recruiter", { "candidate.view": "assigned" }),
        role("evaluator", "Evaluator", {
            "candidate.view": "own",
            "evaluation.view_own": "own",
        }),
    ],
    areas: [
        {
            area: "Candidates",
            permissions: [
                permission("candidate.view", "View candidates"),
                permission("candidate.export", "Export candidates"),
            ],
        },
        {
            area: "Evaluations",
            permissions: [permission("evaluation.view_own", "View own evaluations")],
        },
    ],
    mfa_enforced: true,
};

// A listed user; the overrides say what differs.
export const listedUser = (overrides: Record<string, unknown>) => ({
    id: "u-ben",
    username: "ben.reyes",
    display_name: "Ben Reyes",
    email: "ben@demo.test",
    role_keys: ["recruiter"],
    grants: { "candidate.view": "assigned" },
    is_active: true,
    password_expires_at: null,
    mfa: "off",
    mfa_policy: "roles",
    is_self: false,
    can_manage: true,
    ...overrides,
});

export const ben = listedUser({});
export const ada = listedUser({
    id: "u-ada",
    username: "ada",
    display_name: "Ada Cruz",
    email: null,
    is_self: true,
    can_manage: false,
});
export const cora = listedUser({
    id: "u-cora",
    username: "cora",
    display_name: "Cora Lim",
    role_keys: ["owner"],
    can_manage: false,
});

export type Routes = Record<string, (Reply | Promise<Reply>)[]>;

// A successful answer with a body.
export const ok = (body: unknown, status = 200): Reply => ({ status, body });

// A request that never reaches the server.
export function networkFailure(): Promise<Reply> {
    const failed = Promise.reject<Reply>(new TypeError("Failed to fetch"));
    // Handled here so that an unused reply is not reported as an unhandled rejection.
    failed.catch(() => undefined);
    return failed;
}

// An answer the test sends when it is ready.
export function deferredReply() {
    let send: (reply: Reply) => void = () => undefined;
    const reply = new Promise<Reply>((resolve) => {
        send = resolve;
    });
    return { reply, send };
}

// Opens the real route tree at a path, with the session and both user queries stubbed.
export function openApp(path: string, permissions = ALL_PERMISSIONS, routes: Routes = {}) {
    const log = stubApi({
        [ME]: [ok(meBody(permissions))],
        "GET /api/notifications": [ok({ items: [], unread_count: 0 })],
        [USERS]: [ok([ada, ben, cora])],
        [OPTIONS]: [ok(formOptions)],
        ...routes,
    });
    const rendered = renderWithProviders(appRoutes, path);
    return { log, user: userEvent.setup(), ...rendered };
}

// Loads a query again, as a reconnect does, and waits for the answer.
export async function reload(queryClient: QueryClient, queryKey: readonly string[]) {
    await act(() => queryClient.invalidateQueries({ queryKey }));
}

// Another person signs in on this page, as the tour's user switch does.
export async function switchUser(queryClient: QueryClient) {
    const me = meBody(ALL_PERMISSIONS, "Eve Uy");
    await act(async () => startSession(queryClient, { ...me, user: { ...me.user, id: "u-eve" } }));
}

// Types the admin's password and presses the button of that name.
export async function confirmWith(user: ReturnType<typeof userEvent.setup>, button: string) {
    await user.type(await screen.findByLabelText("Password"), ADMIN_PASSWORD);
    await user.click(screen.getByRole("button", { name: button }));
}
