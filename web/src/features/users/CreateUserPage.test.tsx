import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { count, errorReply, type Reply } from "../../test/stubApi";
import { ME_QUERY_KEY } from "../auth/authApi";
import {
    ADMIN_PASSWORD,
    CREATE,
    ME,
    OPTIONS,
    TEMPORARY_PASSWORD,
    USERS,
    ALL_PERMISSIONS,
    confirmWith,
    deferredReply,
    formOptions,
    listedUser,
    meBody,
    networkFailure,
    ok,
    openApp,
    reload,
    switchUser,
    type Routes,
} from "./userTestKit";
import { FORM_OPTIONS_KEY } from "./usersApi";

const CREATED = ok(
    {
        user: listedUser({ id: "u-new", username: "nia.tan", display_name: "Nia Tan" }),
        temporary_password: TEMPORARY_PASSWORD,
    },
    201,
);
const LOST = "It is not known whether this worked. Check the users list before you try again.";
const NOTE = "They choose their own at the first sign-in. Valid for 7 days.";

afterEach(() => {
    Reflect.deleteProperty(navigator, "clipboard");
});

// The form opened at /users/new, ready to type in.
async function openCreate(create: (Reply | Promise<Reply>)[] = [CREATED], routes: Routes = {}) {
    const app = openApp("/users/new", undefined, { [CREATE]: create, ...routes });
    await screen.findByRole("heading", { name: "Account" });
    return app;
}

type User = ReturnType<typeof userEvent.setup>;

// Fills step 1 and goes on.
async function fillAccount(user: User, name = "Nia Tan", username = "nia.tan", email = "") {
    await user.type(screen.getByLabelText("Name"), name);
    await user.type(screen.getByLabelText("Username"), username);
    if (email) await user.type(screen.getByLabelText("Email (optional)"), email);
    await user.click(screen.getByRole("button", { name: "Next" }));
}

// Ticks the roles and goes on to the confirmation.
async function fillRoles(user: User, ...roles: string[]) {
    for (const name of roles.length ? roles : ["Recruiter"]) {
        await user.click(screen.getByRole("checkbox", { name }));
    }
    await user.click(screen.getByRole("button", { name: "Next" }));
}

// Walks through all steps and sends.
async function createUser(user: User) {
    await fillAccount(user);
    await fillRoles(user);
    await confirmWith(user, "Create user");
}

// The step marked as current.
const currentStep = () =>
    within(screen.getByRole("list", { name: "Steps" }))
        .getAllByRole("listitem")
        .find((item) => item.getAttribute("aria-current") === "step")?.textContent;

describe("CreateUserPage access", () => {
    it("says so and requests nothing without user.invite", async () => {
        const { log } = openApp("/users/new", ["user.view", "role.manage"]);
        expect(
            await screen.findByText("You do not have permission to create users."),
        ).toBeInTheDocument();
        expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
        expect(count(log, USERS)).toBe(0);
        expect(count(log, OPTIONS)).toBe(0);
    });
});

describe("CreateUserPage steps", () => {
    it("shows the three steps, marks the current one and focuses its heading", async () => {
        const { user } = await openCreate();
        const steps = within(screen.getByRole("list", { name: "Steps" })).getAllByRole("listitem");
        expect(steps.map((item) => item.textContent)).toEqual([
            "1 Account",
            "2 Setup",
            "3 Confirm",
        ]);
        expect(currentStep()).toBe("1 Account");
        expect(screen.getByRole("heading", { name: "Account" })).toHaveFocus();
        await fillAccount(user);
        expect(currentStep()).toBe("2 Setup");
        expect(screen.getByRole("heading", { name: "Setup" })).toHaveFocus();
        await fillRoles(user);
        expect(currentStep()).toBe("3 Confirm");
        expect(screen.getByRole("heading", { name: "Confirm" })).toHaveFocus();
    });

    it("asks for a name and a username before the roles", async () => {
        const { user } = await openCreate();
        await user.click(screen.getByRole("button", { name: "Next" }));
        expect(screen.getByLabelText("Name")).toHaveFocus();
        expect(screen.getByLabelText("Name")).toHaveAccessibleDescription("Enter a name.");
        await user.type(screen.getByLabelText("Name"), "Nia");
        await user.type(screen.getByLabelText("Username"), "   ");
        await user.click(screen.getByRole("button", { name: "Next" }));
        expect(screen.getByLabelText("Username")).toHaveFocus();
        expect(screen.getByLabelText("Username")).toHaveAccessibleDescription("Enter a username.");
        expect(screen.getByLabelText("Name")).not.toHaveAccessibleDescription();
    });

    it("asks for at least one role", async () => {
        const { user } = await openCreate();
        await fillAccount(user);
        await user.click(screen.getByRole("button", { name: "Next" }));
        expect(screen.getByRole("alert")).toHaveTextContent("Choose at least one role.");
        expect(screen.getByRole("group", { name: "Roles" })).toHaveFocus();
        expect(currentStep()).toBe("2 Setup");
    });

    it("keeps what was typed when going back, but not the admin's password", async () => {
        const { user } = await openCreate();
        await fillAccount(user, "Nia Tan", "nia.tan", "nia@demo.test");
        await fillRoles(user, "Recruiter", "Evaluator");
        await user.type(screen.getByLabelText("Password"), ADMIN_PASSWORD);
        await user.click(screen.getByRole("button", { name: "Back" }));
        expect(screen.getByRole("checkbox", { name: "Recruiter" })).toBeChecked();
        expect(screen.getByRole("checkbox", { name: "Evaluator" })).toBeChecked();
        await user.click(screen.getByRole("button", { name: "Back" }));
        expect(screen.getByLabelText("Name")).toHaveValue("Nia Tan");
        expect(screen.getByLabelText("Username")).toHaveValue("nia.tan");
        expect(screen.getByLabelText("Email (optional)")).toHaveValue("nia@demo.test");
        await user.click(screen.getByRole("button", { name: "Next" }));
        await user.click(screen.getByRole("button", { name: "Next" }));
        expect(screen.getByLabelText("Password")).toHaveValue("");
    });

    it("disables roles that cannot be assigned and says why", async () => {
        const { user } = await openCreate();
        await fillAccount(user);
        const owner = screen.getByRole("checkbox", { name: "Owner" });
        expect(owner).toBeDisabled();
        expect(owner).toHaveAccessibleDescription("Has privileges you do not have.");
        expect(screen.getByRole("checkbox", { name: "Recruiter" })).toBeEnabled();
        expect(screen.getAllByText("Has privileges you do not have.")).toHaveLength(1);
    });

    it("repeats name, username, roles and combined privileges and asks for the password", async () => {
        const { user } = await openCreate();
        await fillAccount(user);
        await fillRoles(user, "Evaluator", "Recruiter");
        expect(screen.getByText("Nia Tan")).toBeInTheDocument();
        expect(screen.getByText("nia.tan")).toBeInTheDocument();
        expect(screen.getByText("Recruiter, Evaluator")).toBeInTheDocument();
        await user.click(
            screen.getByRole("button", { name: "2 of 3 · show privileges of Nia Tan" }),
        );
        // The wider of the two scopes of the same permission.
        expect(screen.getByText("View candidates: Assigned jobs")).toBeInTheDocument();
        expect(screen.getByText("View own evaluations: Own")).toBeInTheDocument();
        expect(screen.getByLabelText("Password")).toHaveValue("");
    });
});

describe("CreateUserPage MFA", () => {
    const radio = (name: string) => screen.getByRole("radio", { name });

    it("follows the ticked roles unless told otherwise", async () => {
        const { user } = await openCreate();
        await fillAccount(user);
        expect(radio("Follow the roles (now: not required)")).toBeChecked();
        await user.click(screen.getByRole("checkbox", { name: "Evaluator" }));
        expect(radio("Follow the roles (now: not required)")).toBeChecked();
        await user.click(screen.getByRole("checkbox", { name: "Recruiter" }));
        expect(radio("Follow the roles (now: required)")).toBeChecked();
        expect(radio("Required")).not.toBeChecked();
        expect(radio("Not required")).not.toBeChecked();
        expect(screen.queryByText(/does not require MFA/)).not.toBeInTheDocument();
    });

    it.each([
        ["Follow the roles (now: not required)", "Follows the roles (now: not required)", "roles"],
        ["Required", "Required", "required"],
        ["Not required", "Not required", "not_required"],
    ])("repeats and sends %s", async (name, summary, policy) => {
        const { log, user } = await openCreate();
        await fillAccount(user);
        await user.click(radio(name));
        await fillRoles(user, "Evaluator");
        expect(screen.getByText("MFA").nextElementSibling).toHaveTextContent(summary);
        await confirmWith(user, "Create user");
        await screen.findByText(TEMPORARY_PASSWORD);
        expect(log.find((entry) => entry.key === CREATE)?.body).toMatchObject({
            mfa_policy: policy,
        });
    });

    it("leaves it to the roles without role.manage", async () => {
        const { log, user } = openApp("/users/new", ["user.view", "user.invite"], {
            [CREATE]: [CREATED],
        });
        await screen.findByRole("heading", { name: "Account" });
        await fillAccount(user);
        expect(screen.queryByRole("radio")).not.toBeInTheDocument();
        await fillRoles(user);
        await confirmWith(user, "Create user");
        await screen.findByText(TEMPORARY_PASSWORD);
        expect(log.find((entry) => entry.key === CREATE)?.body).toMatchObject({
            mfa_policy: "roles",
        });
    });

    it("sends no choice that the caller may no longer make", async () => {
        const { log, user, queryClient } = await openCreate([CREATED], {
            [ME]: [ok(meBody(ALL_PERMISSIONS)), ok(meBody(["user.view", "user.invite"]))],
        });
        await fillAccount(user);
        await user.click(radio("Required"));
        await reload(queryClient, ME_QUERY_KEY);
        await waitFor(() => expect(screen.queryByRole("radio")).not.toBeInTheDocument());
        await fillRoles(user);
        await confirmWith(user, "Create user");
        await screen.findByText(TEMPORARY_PASSWORD);
        expect(log.find((entry) => entry.key === CREATE)?.body).toMatchObject({
            mfa_policy: "roles",
        });
    });

    it("says that the setting has no effect where MFA is not enforced", async () => {
        const { user } = await openCreate([CREATED], {
            [OPTIONS]: [ok({ ...formOptions, mfa_enforced: false })],
        });
        await fillAccount(user);
        expect(screen.getByRole("group", { name: "MFA" })).toHaveAccessibleDescription(
            "This installation does not require MFA, so this setting has no effect.",
        );
    });
});

describe("CreateUserPage saving", () => {
    it("sends trimmed values, no email as null, and the admin's password", async () => {
        const { log, user } = await openCreate();
        await fillAccount(user, "  Nia Tan ", " nia.tan ");
        await fillRoles(user);
        await confirmWith(user, "Create user");
        await screen.findByText(TEMPORARY_PASSWORD);
        expect(log.find((entry) => entry.key === CREATE)?.body).toEqual({
            username: "nia.tan",
            display_name: "Nia Tan",
            email: null,
            role_keys: ["recruiter"],
            mfa_policy: "roles",
            password: ADMIN_PASSWORD,
        });
    });

    it.each([
        ["user.username_taken", 409, "Username", "That username is already taken."],
        ["user.invalid_username", 422, "Username", "Use 3 to 64 letters, digits or . _ - @."],
        ["user.invalid_name", 422, "Name", "Enter a name."],
        ["user.invalid_email", 422, "Email (optional)", "Enter a valid email address."],
    ])("returns to step 1 at the field for %s", async (code, status, label, message) => {
        const { user } = await openCreate([errorReply(status, code)]);
        await createUser(user);
        const field = await screen.findByLabelText(label);
        await waitFor(() => expect(field).toHaveFocus());
        expect(field).toHaveAccessibleDescription(message);
        expect(field).toHaveAttribute("aria-invalid", "true");
        expect(currentStep()).toBe("1 Account");
    });

    it("says at the field that a value is too long", async () => {
        const tooLong: Reply = {
            status: 422,
            body: {
                error: {
                    code: "request.validation_error",
                    message: "server text",
                    details: { errors: [{ loc: ["body", "username"], type: "string_too_long" }] },
                },
            },
        };
        const { user } = await openCreate([tooLong]);
        await createUser(user);
        const field = await screen.findByLabelText("Username");
        expect(field).toHaveAccessibleDescription("This is too long.");
    });

    it.each([
        ["user.role_required", 422, "Choose at least one role."],
        ["user.role_not_assignable", 403, "You can only assign roles within your own permissions."],
    ])("returns to the roles for %s and loads them again", async (code, status, message) => {
        const { log, user } = await openCreate([errorReply(status, code)]);
        await createUser(user);
        expect(await screen.findByRole("group", { name: "Roles" })).toHaveFocus();
        expect(screen.getByRole("alert")).toHaveTextContent(message);
        await waitFor(() => expect(count(log, OPTIONS)).toBe(2));
    });

    it("stays at the password when it is wrong, emptied and focused", async () => {
        const { user } = await openCreate([errorReply(401, "auth.invalid_credentials")]);
        await createUser(user);
        expect(await screen.findByRole("alert")).toHaveTextContent("Wrong password.");
        expect(currentStep()).toBe("3 Confirm");
        expect(screen.getByLabelText("Password")).toHaveValue("");
        await waitFor(() => expect(screen.getByLabelText("Password")).toHaveFocus());
    });

    it("stays at the password after too many attempts and says how long to wait", async () => {
        const reply = errorReply(429, "auth.too_many_attempts", { "Retry-After": "120" });
        const { user } = await openCreate([reply]);
        await createUser(user);
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Too many attempts. Try again in 2 minutes.",
        );
        expect(currentStep()).toBe("3 Confirm");
    });

    it("shows a missing permission as a message", async () => {
        const { user } = await openCreate([errorReply(403, "authz.missing_permission")]);
        await createUser(user);
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "You do not have permission to do this.",
        );
        expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    });

    it.each([
        ["a network error", () => networkFailure()],
        ["a server fault without an answer", () => ({ status: 502 })],
        ["an internal error", () => errorReply(500, "internal.unexpected")],
        ["an answer of the wrong shape", () => ok({}, 201)],
    ])("does not retry and says it is unknown after %s", async (_name, reply) => {
        const { log, user } = await openCreate([reply()]);
        await createUser(user);
        expect(await screen.findByRole("alert")).toHaveTextContent(LOST);
        expect(screen.getByRole("link", { name: "Go to the users list" })).toHaveAttribute(
            "href",
            "/users",
        );
        expect(count(log, CREATE)).toBe(1);
        await user.click(screen.getByRole("button", { name: "Back to the form" }));
        expect(screen.getByRole("heading", { name: "Confirm" })).toBeInTheDocument();
        expect(screen.getByLabelText("Password")).toHaveValue("");
        expect(count(log, CREATE)).toBe(1);
    });

    it("sends one request for two clicks", async () => {
        const { reply, send } = deferredReply();
        const { log, user } = await openCreate([reply]);
        await createUser(user);
        await user.click(screen.getByRole("button", { name: "Checking..." }));
        await user.type(screen.getByLabelText("Password"), "{Enter}");
        send(CREATED);
        await screen.findByText(TEMPORARY_PASSWORD);
        expect(count(log, CREATE)).toBe(1);
    });

    it("goes to the sign-in page when the session has ended", async () => {
        const { router, user } = await openCreate([errorReply(401, "auth.not_authenticated")], {
            [ME]: [
                ok(meBody(["user.view", "user.invite"])),
                errorReply(401, "auth.not_authenticated"),
            ],
        });
        await createUser(user);
        await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    });
});

describe("CreateUserPage temporary password", () => {
    // A user created, the password on screen.
    async function created(routes: Routes = {}) {
        const app = await openCreate([CREATED], routes);
        await createUser(app.user);
        await screen.findByText(TEMPORARY_PASSWORD);
        return app;
    }

    it("shows it once with the username, the note and the focus on its heading", async () => {
        await created();
        const heading = screen.getByRole("heading", { name: "Temporary password for nia.tan" });
        expect(heading).toHaveFocus();
        expect(heading).toHaveAccessibleDescription(`${TEMPORARY_PASSWORD} ${NOTE}`);
        expect(screen.getByText(NOTE)).toBeInTheDocument();
    });

    it("copies it", async () => {
        const writeText = vi.fn(async () => undefined);
        const { user } = await openCreate();
        // After userEvent.setup, which installs a clipboard of its own.
        Object.defineProperty(navigator, "clipboard", {
            configurable: true,
            value: { writeText },
        });
        await createUser(user);
        await user.click(await screen.findByRole("button", { name: "Copy" }));
        expect(writeText).toHaveBeenCalledWith(TEMPORARY_PASSWORD);
        expect(await screen.findByText("Copied")).toBeInTheDocument();
    });

    it("offers no Copy without a secure context", async () => {
        const { user } = await openCreate();
        Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
        await createUser(user);
        await screen.findByText(TEMPORARY_PASSWORD);
        expect(screen.queryByRole("button", { name: "Copy" })).not.toBeInTheDocument();
    });

    it("keeps neither password in a cache, storage or the address", async () => {
        const { queryClient, router } = await created();
        const kept = JSON.stringify([
            queryClient
                .getQueryCache()
                .getAll()
                .map((query) => [query.queryKey, query.state.data]),
            queryClient
                .getMutationCache()
                .getAll()
                .map((mutation) => mutation.state),
            { ...localStorage },
            { ...sessionStorage },
            router.state.location,
        ]);
        expect(kept).not.toContain(TEMPORARY_PASSWORD);
        expect(kept).not.toContain(ADMIN_PASSWORD);
    });

    it("is gone after leaving and returning", async () => {
        const { router } = await created();
        await router.navigate("/users");
        await screen.findByRole("heading", { name: "Users" });
        await router.navigate(-1);
        expect(await screen.findByRole("heading", { name: "Account" })).toBeInTheDocument();
        expect(screen.queryByText(TEMPORARY_PASSWORD)).not.toBeInTheDocument();
        expect(screen.getByLabelText("Name")).toHaveValue("");
    });

    it("loads the list again after creating", async () => {
        const app = openApp("/users", undefined, { [CREATE]: [CREATED] });
        await app.user.click(await screen.findByRole("link", { name: "Create user" }));
        await screen.findByRole("heading", { name: "Account" });
        expect(count(app.log, USERS)).toBe(1);
        await createUser(app.user);
        await app.user.click(await screen.findByRole("link", { name: "Done" }));
        await waitFor(() => expect(count(app.log, USERS)).toBe(2));
    });

    it("says when it could not be copied", async () => {
        const { user } = await openCreate();
        const writeText = vi.fn(async () => Promise.reject(new Error("denied")));
        Object.defineProperty(navigator, "clipboard", {
            configurable: true,
            value: { writeText },
        });
        await createUser(user);
        await user.click(await screen.findByRole("button", { name: "Copy" }));
        expect(
            await screen.findByText("Could not copy. Select the password and copy it."),
        ).toBeInTheDocument();
        expect(screen.getByText(TEMPORARY_PASSWORD)).toBeInTheDocument();
    });

    it("stays when the permission to create is gone, and when the form changed", async () => {
        const allowed = ["user.view", "user.invite"];
        const { queryClient, log } = await created({
            [ME]: [ok(meBody(allowed)), ok(meBody(["user.view"]))],
            [OPTIONS]: [ok(formOptions), errorReply(403, "authz.missing_permission")],
        });
        await reload(queryClient, FORM_OPTIONS_KEY);
        // Last: without the permission the page does not ask for the options again.
        await reload(queryClient, ME_QUERY_KEY);
        expect(count(log, OPTIONS)).toBe(2);
        expect(count(log, ME)).toBe(2);
        expect(screen.getByText(TEMPORARY_PASSWORD)).toBeInTheDocument();
    });

    it("is removed when the session has ended", async () => {
        const { queryClient, router } = await created({
            [ME]: [ok(meBody(ALL_PERMISSIONS)), errorReply(401, "auth.not_authenticated")],
        });
        await reload(queryClient, ME_QUERY_KEY);
        await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
        expect(screen.queryByText(TEMPORARY_PASSWORD)).not.toBeInTheDocument();
    });

    it("is removed when another user signs in", async () => {
        const { queryClient } = await created();
        await switchUser(queryClient);
        await waitFor(() => expect(screen.queryByText(TEMPORARY_PASSWORD)).not.toBeInTheDocument());
    });
});

describe("CreateUserPage outcomes that leave the form", () => {
    it.each([
        ["user.changed", 409, "Something went wrong. Check the users list before you try again."],
        ["auth.not_authenticated", 401, "Your session changed. Try again."],
    ])("shows a message for %s instead of staying locked", async (code, status, message) => {
        const { user } = await openCreate([errorReply(status, code)]);
        await createUser(user);
        expect(await screen.findByRole("alert")).toHaveTextContent(message);
        expect(screen.queryByRole("button", { name: "Checking..." })).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Back to the form" }));
        expect(screen.getByLabelText("Password")).toHaveValue("");
    });
});
