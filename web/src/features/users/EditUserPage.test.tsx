import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { count, errorReply, type Reply } from "../../test/stubApi";
import {
    ADMIN_PASSWORD,
    ALL_PERMISSIONS,
    ME,
    OPTIONS,
    TEMPORARY_PASSWORD,
    USERS,
    ada,
    ben,
    confirmWith,
    listedUser,
    meBody,
    networkFailure,
    ok,
    openApp,
    type Routes,
} from "./userTestKit";
import { USERS_KEY } from "./usersApi";

const SAVE = "PUT /api/users/u-ben";
const NEW_PASSWORD = "POST /api/users/u-ben/temporary-password";
const DEACTIVATE = "POST /api/users/u-ben/deactivate";
const REACTIVATE = "POST /api/users/u-ben/reactivate";
const PASSWORD_REPLY = ok({ temporary_password: TEMPORARY_PASSWORD });
const DONE: Reply = { status: 204 };
const CHANGED = "Someone else changed this user. Check the roles and save again.";
const LOST = "It is not known whether this worked. Check the users list before you try again.";
const inactiveBen = listedUser({ is_active: false });

type User = ReturnType<typeof userEvent.setup>;

// Ben's edit page, loaded.
async function openBen(routes: Routes = {}, permissions = ALL_PERMISSIONS) {
    const app = openApp("/users/u-ben", permissions, routes);
    await screen.findByRole("heading", { name: "Edit ben.reyes" });
    return app;
}

// Replaces the content of a field.
async function retype(user: User, label: string, text: string) {
    await user.clear(screen.getByLabelText(label));
    await user.type(screen.getByLabelText(label), text);
}

// Presses Save and confirms with the password.
async function save(user: User) {
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await confirmWith(user, "Continue");
}

// The bodies of all calls of a route.
const bodies = (log: { key: string; body: unknown }[], key: string) =>
    log.filter((entry) => entry.key === key).map((entry) => entry.body);

// The names of the three actions that are offered.
const offeredActions = () =>
    ["New temporary password", "Deactivate", "Reactivate"].filter((name) =>
        screen.queryByRole("button", { name }),
    );

describe("EditUserPage access", () => {
    it.each([
        [["role.manage", "user.deactivate"], "You do not have permission to view users."],
        [["user.view", "user.invite"], "You do not have permission to change users."],
    ])("requests no users for %j", async (permissions, message) => {
        const { log } = openApp("/users/u-ben", permissions);
        expect(await screen.findByText(message)).toBeInTheDocument();
        expect(count(log, USERS)).toBe(0);
        expect(count(log, OPTIONS)).toBe(0);
    });

    it("says that an unknown user does not exist", async () => {
        openApp("/users/u-nobody");
        expect(await screen.findByText("This user does not exist.")).toBeInTheDocument();
    });

    it("shows no form for someone with more privileges", async () => {
        openApp("/users/u-cora");
        expect(
            await screen.findByText(
                "This user has privileges that you do not have, so you cannot change them.",
            ),
        ).toBeInTheDocument();
        expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
        expect(offeredActions()).toEqual([]);
    });

    it("offers form and new password, but no Deactivate, without user.deactivate", async () => {
        await openBen({}, ["user.view", "role.manage"]);
        expect(screen.getByLabelText("Name")).toHaveValue("Ben Reyes");
        expect(offeredActions()).toEqual(["New temporary password"]);
    });

    it("offers only Deactivate with user.deactivate alone", async () => {
        const { log } = await openBen({}, ["user.view", "user.deactivate"]);
        expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
        expect(offeredActions()).toEqual(["Deactivate"]);
        expect(count(log, OPTIONS)).toBe(0);
    });

    it("offers Reactivate for an inactive user", async () => {
        await openBen({ [USERS]: [ok([ada, inactiveBen])] });
        expect(offeredActions()).toEqual(["New temporary password", "Reactivate"]);
    });
});

describe("EditUserPage own account", () => {
    it("disables one's own roles and offers no actions", async () => {
        openApp("/users/u-ada");
        expect(await screen.findByLabelText("Name")).toHaveValue("Ada Cruz");
        for (const box of screen.getAllByRole("checkbox")) expect(box).toBeDisabled();
        expect(screen.getByRole("group", { name: "Roles" })).toHaveAccessibleDescription(
            "Someone else has to change your roles.",
        );
        expect(screen.queryByText("Has privileges you do not have.")).not.toBeInTheDocument();
        expect(offeredActions()).toEqual([]);
    });

    it("saves one's own name and shows it in the header", async () => {
        const renamed = { ...ada, display_name: "Ada C" };
        const { log, user } = openApp("/users/u-ada", ALL_PERMISSIONS, {
            [ME]: [ok(meBody(ALL_PERMISSIONS)), ok(meBody(ALL_PERMISSIONS, "Ada C"))],
            "PUT /api/users/u-ada": [ok(renamed)],
        });
        await screen.findByLabelText("Name");
        await retype(user, "Name", "Ada C");
        await save(user);
        expect(await screen.findByRole("link", { name: "Ada C (ada)" })).toBeInTheDocument();
        expect(bodies(log, "PUT /api/users/u-ada")).toEqual([
            {
                username: "ada",
                display_name: "Ada C",
                email: null,
                role_keys: ["recruiter"],
                expected_role_keys: ["recruiter"],
                password: ADMIN_PASSWORD,
            },
        ]);
    });

    it("shows one's own save as done when the session cannot be loaded again", async () => {
        const { user } = openApp("/users/u-ada", ALL_PERMISSIONS, {
            [ME]: [ok(meBody(ALL_PERMISSIONS)), errorReply(500, "internal.unexpected")],
            "PUT /api/users/u-ada": [ok(ada)],
        });
        await screen.findByLabelText("Name");
        await save(user);
        expect(await screen.findByText("Changes saved.")).toBeInTheDocument();
        await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
        expect(screen.getByLabelText("Name")).toBeInTheDocument();
    });

    it("says to ask someone else without role.manage", async () => {
        openApp("/users/u-ada", ["user.view", "user.deactivate"]);
        expect(
            await screen.findByText("Someone else has to change your account."),
        ).toBeInTheDocument();
        expect(offeredActions()).toEqual([]);
    });
});

describe("EditUserPage saving", () => {
    const saved = listedUser({ display_name: "Benjamin", role_keys: ["evaluator", "recruiter"] });

    it("sends the new values and the roles the form was opened with", async () => {
        const { log, user } = await openBen({ [SAVE]: [ok(saved)] });
        await retype(user, "Name", " Benjamin ");
        await user.clear(screen.getByLabelText("Email (optional)"));
        await user.click(screen.getByRole("checkbox", { name: "Evaluator" }));
        await save(user);
        expect(await screen.findByRole("status")).toHaveTextContent("Changes saved.");
        expect(bodies(log, SAVE)).toEqual([
            {
                username: "ben.reyes",
                display_name: "Benjamin",
                email: null,
                role_keys: ["recruiter", "evaluator"],
                expected_role_keys: ["recruiter"],
                password: ADMIN_PASSWORD,
            },
        ]);
        await waitFor(() => expect(count(log, USERS)).toBe(2));
    });

    it("sends the saved roles as expected at the next save", async () => {
        const { log, user } = await openBen({ [SAVE]: [ok(saved)] });
        await user.click(screen.getByRole("checkbox", { name: "Evaluator" }));
        await save(user);
        await screen.findByText("Changes saved.");
        await save(user);
        await waitFor(() => expect(count(log, SAVE)).toBe(2));
        expect(bodies(log, SAVE)[1]).toMatchObject({
            expected_role_keys: ["evaluator", "recruiter"],
        });
    });

    it("is not overwritten by a refetch and keeps the opened roles as expected", async () => {
        const elsewhere = listedUser({ display_name: "Other", role_keys: ["evaluator"] });
        const { log, user, queryClient } = await openBen({
            [USERS]: [ok([ben]), ok([elsewhere])],
            [SAVE]: [ok(saved)],
        });
        await retype(user, "Name", "Typed");
        await queryClient.invalidateQueries({ queryKey: USERS_KEY });
        await waitFor(() => expect(count(log, USERS)).toBe(2));
        expect(screen.getByLabelText("Name")).toHaveValue("Typed");
        expect(screen.getByRole("checkbox", { name: "Recruiter" })).toBeChecked();
        expect(screen.getByRole("checkbox", { name: "Evaluator" })).not.toBeChecked();
        await save(user);
        await screen.findByText("Changes saved.");
        expect(bodies(log, SAVE)[0]).toMatchObject({ expected_role_keys: ["recruiter"] });
    });

    it("loads the user again after user.changed, then saves with the new roles", async () => {
        const theirs = listedUser({
            display_name: "Ben R",
            email: null,
            role_keys: ["evaluator"],
        });
        const { log, user } = await openBen({
            [USERS]: [ok([ben]), ok([theirs])],
            [SAVE]: [errorReply(409, "user.changed"), ok(theirs)],
        });
        await retype(user, "Name", "Typed");
        await save(user);
        expect(await screen.findByRole("alert")).toHaveTextContent(CHANGED);
        expect(screen.getByLabelText("Name")).toHaveValue("Ben R");
        expect(screen.getByLabelText("Email (optional)")).toHaveValue("");
        expect(screen.getByRole("checkbox", { name: "Evaluator" })).toBeChecked();
        expect(screen.getByRole("checkbox", { name: "Recruiter" })).not.toBeChecked();
        await save(user);
        await screen.findByText("Changes saved.");
        expect(bodies(log, SAVE)[1]).toMatchObject({ expected_role_keys: ["evaluator"] });
    });

    it("keeps the typed values but not the password after Cancel", async () => {
        const { user } = await openBen();
        await retype(user, "Name", "Typed");
        await user.click(screen.getByRole("button", { name: "Save changes" }));
        await user.type(screen.getByLabelText("Password"), ADMIN_PASSWORD);
        await user.click(screen.getByRole("button", { name: "Cancel" }));
        expect(screen.getByLabelText("Name")).toHaveValue("Typed");
        expect(screen.getByRole("heading", { name: "Edit ben.reyes" })).toHaveFocus();
        await user.click(screen.getByRole("button", { name: "Save changes" }));
        expect(screen.getByLabelText("Password")).toHaveValue("");
    });

    it("asks for a name and a role before the password", async () => {
        const { user } = await openBen();
        await user.clear(screen.getByLabelText("Name"));
        await user.click(screen.getByRole("button", { name: "Save changes" }));
        expect(screen.getByLabelText("Name")).toHaveFocus();
        expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
        await user.type(screen.getByLabelText("Name"), "Ben");
        await user.click(screen.getByRole("checkbox", { name: "Recruiter" }));
        await user.click(screen.getByRole("button", { name: "Save changes" }));
        expect(screen.getByRole("alert")).toHaveTextContent("Choose at least one role.");
        expect(screen.getByRole("group", { name: "Roles" })).toHaveFocus();
    });

    it("shows the combined privileges of the chosen roles", async () => {
        const { user } = await openBen();
        await user.click(screen.getByRole("checkbox", { name: "Evaluator" }));
        await user.click(
            screen.getByRole("button", { name: "2 of 3 · show privileges of Ben Reyes" }),
        );
        expect(screen.getByText("View candidates: Assigned jobs")).toBeInTheDocument();
    });

    it("cannot save a user holding a role that cannot be assigned", async () => {
        const holder = listedUser({ role_keys: ["owner", "recruiter"] });
        await openBen({ [USERS]: [ok([holder])] });
        const owner = screen.getByRole("checkbox", { name: "Owner" });
        expect(owner).toBeChecked();
        expect(owner).toBeDisabled();
        expect(owner).toHaveAccessibleDescription("Has privileges you do not have.");
        expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
        expect(
            screen.getByText("You cannot save: this user has a role you cannot assign."),
        ).toBeInTheDocument();
    });

    it.each([
        ["user.username_taken", 409, "Username", "That username is already taken."],
        ["user.invalid_email", 422, "Email (optional)", "Enter a valid email address."],
    ])("shows %s at its field", async (code, status, label, message) => {
        const { user } = await openBen({ [SAVE]: [errorReply(status, code)] });
        await save(user);
        const field = await screen.findByLabelText(label);
        await waitFor(() => expect(field).toHaveFocus());
        expect(field).toHaveAccessibleDescription(message);
    });

    it.each([
        ["role.last_owner", 409, "An organization must keep at least one active owner."],
        ["user.role_not_assignable", 403, "You can only assign roles within your own permissions."],
    ])("shows %s at the roles", async (code, status, message) => {
        const { user } = await openBen({ [SAVE]: [errorReply(status, code)] });
        await save(user);
        expect(await screen.findByRole("group", { name: "Roles" })).toHaveFocus();
        expect(screen.getByRole("alert")).toHaveTextContent(message);
    });

    it.each([
        ["user.not_manageable", 403, "This user has privileges that you do not have."],
        [
            "user.own_account",
            409,
            "You cannot do this to your own account. Ask another administrator.",
        ],
        ["authz.missing_permission", 403, "You do not have permission to do this."],
        ["resource.not_found", 404, "This user does not exist."],
    ])("shows %s as a message", async (code, status, message) => {
        const { log, user } = await openBen({ [SAVE]: [errorReply(status, code)] });
        await save(user);
        expect(await screen.findByRole("alert")).toHaveTextContent(message);
        expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
        await waitFor(() => expect(count(log, USERS)).toBe(2));
    });

    it("stays at the password when it is wrong", async () => {
        const { user } = await openBen({
            [SAVE]: [errorReply(401, "auth.invalid_credentials")],
        });
        await save(user);
        expect(await screen.findByRole("alert")).toHaveTextContent("Wrong password.");
        expect(screen.getByLabelText("Password")).toHaveValue("");
    });

    it("returns to the form when the session token changed but someone is signed in", async () => {
        const { user } = await openBen({
            [SAVE]: [errorReply(401, "auth.not_authenticated")],
        });
        await save(user);
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Your session changed. Try again.",
        );
        expect(screen.getByLabelText("Name")).toBeInTheDocument();
    });
});

describe("EditUserPage actions", () => {
    it.each([
        [
            "New temporary password",
            "Signs this user out everywhere. Their current password stops working.",
            NEW_PASSWORD,
            PASSWORD_REPLY,
            ben,
        ],
        [
            "Deactivate",
            "This user is signed out and cannot sign in until you reactivate them.",
            DEACTIVATE,
            DONE,
            ben,
        ],
        ["Reactivate", "This user can sign in again.", REACTIVATE, DONE, inactiveBen],
    ])(
        "%s says what it does, asks for the password and loads the list again",
        async (name, explanation, route, reply, listed) => {
            const { log, user } = await openBen({ [USERS]: [ok([listed])], [route]: [reply] });
            await user.click(screen.getByRole("button", { name }));
            expect(screen.getByText(explanation)).toBeInTheDocument();
            expect(screen.queryByText(/other devices/)).not.toBeInTheDocument();
            expect(screen.getByLabelText("Password")).toHaveFocus();
            expect(count(log, route)).toBe(0);
            const before = count(log, USERS);
            await confirmWith(user, "Continue");
            await waitFor(() => expect(count(log, USERS)).toBe(before + 1));
            expect(bodies(log, route)).toEqual([{ password: ADMIN_PASSWORD }]);
        },
    );

    it.each([
        ["Deactivate", DEACTIVATE, ben, "User deactivated.", "Reactivate"],
        ["Reactivate", REACTIVATE, inactiveBen, "User reactivated.", "Deactivate"],
    ])(
        "%s is shown as done even when the list cannot be loaded",
        async (name, route, listed, notice, next) => {
            const { user } = await openBen({
                [USERS]: [ok([listed]), errorReply(500, "internal.unexpected")],
                [route]: [DONE],
            });
            await user.click(screen.getByRole("button", { name }));
            await confirmWith(user, "Continue");
            expect(await screen.findByRole("status")).toHaveTextContent(notice);
            expect(await screen.findByRole("button", { name: next })).toBeInTheDocument();
            expect(screen.queryByRole("alert")).not.toBeInTheDocument();
        },
    );

    // Gives Ben a new password and waits for it.
    async function newPassword() {
        const app = await openBen({ [NEW_PASSWORD]: [PASSWORD_REPLY] });
        await app.user.click(screen.getByRole("button", { name: "New temporary password" }));
        await confirmWith(app.user, "Continue");
        await screen.findByText(TEMPORARY_PASSWORD);
        return app;
    }

    it("shows the new password with the username and keeps it nowhere", async () => {
        const { queryClient, router } = await newPassword();
        const heading = screen.getByRole("heading", {
            name: "Temporary password for ben.reyes",
        });
        expect(heading).toHaveFocus();
        expect(
            screen.getByText("They choose their own at the first sign-in. Valid for 7 days."),
        ).toBeInTheDocument();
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

    it("forgets the new password after Done", async () => {
        const { user } = await newPassword();
        await user.click(screen.getByRole("button", { name: "Done" }));
        expect(screen.queryByText(TEMPORARY_PASSWORD)).not.toBeInTheDocument();
        expect(screen.getByRole("heading", { name: "Edit ben.reyes" })).toHaveFocus();
    });

    it("forgets the new password after leaving", async () => {
        const { router } = await newPassword();
        await router.navigate("/users");
        await screen.findByRole("heading", { name: "Users" });
        await router.navigate(-1);
        await screen.findByRole("heading", { name: "Edit ben.reyes" });
        expect(screen.queryByText(TEMPORARY_PASSWORD)).not.toBeInTheDocument();
    });

    it("forgets the new password when another user is opened", async () => {
        const { router } = await newPassword();
        await router.navigate("/users/u-ada");
        expect(await screen.findByRole("heading", { name: "Edit ada" })).toBeInTheDocument();
        expect(screen.queryByText(TEMPORARY_PASSWORD)).not.toBeInTheDocument();
    });

    it("does not retry a new password whose answer was lost", async () => {
        const { log, user } = await openBen({ [NEW_PASSWORD]: [networkFailure()] });
        await user.click(screen.getByRole("button", { name: "New temporary password" }));
        await confirmWith(user, "Continue");
        expect(await screen.findByRole("alert")).toHaveTextContent(LOST);
        expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
        expect(count(log, NEW_PASSWORD)).toBe(1);
    });

    it("names the last owner rule when deactivating", async () => {
        const { user } = await openBen({ [DEACTIVATE]: [errorReply(409, "role.last_owner")] });
        await user.click(screen.getByRole("button", { name: "Deactivate" }));
        await confirmWith(user, "Continue");
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "An organization must keep at least one active owner.",
        );
        expect(within(screen.getByRole("alert")).queryByRole("button")).not.toBeInTheDocument();
    });
});
