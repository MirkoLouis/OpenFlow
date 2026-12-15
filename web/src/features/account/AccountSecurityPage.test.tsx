import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders } from "../../test/renderWithProviders";
import { count, errorReply, stubApi, type Reply } from "../../test/stubApi";
import { appRoutes } from "../../routes/router";

const PASSWORD = "pw-never-cached";
const SECRET = "JBSWY3DPEHPK3PXP";
const CODES = Array.from({ length: 10 }, (_, index) => `RCVR-000${index}-ZZZZ-YYYY`);
const ME = {
    user: { id: "0190a000-0000-7000-8000-000000000001", email: "a@b.test", display_name: "Ada" },
    org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
    roles: ["evaluator"],
    permissions: {},
};
const CODE_FIELD = "Code from your app or a recovery code";
const WRONG_CODE =
    "That code did not work. Check that your phone's clock is right, and try the newest code. If you just used this code, wait for the next one.";

type Routes = Record<string, (Reply | Promise<Reply>)[]>;

// A status answer of the account page.
const statusReply = (enabled: boolean, left: number, required = false): Reply => ({
    status: 200,
    body: { enabled, required, recovery_codes_left: left },
});
const OFF = statusReply(false, 0);
const ON = statusReply(true, 9);
const ENROLLMENT: Reply = {
    status: 200,
    body: { secret: SECRET, qr_data_uri: "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=" },
};
const NEW_CODES: Reply = { status: 200, body: { recovery_codes: CODES } };

// Opens the real route tree on the account page (shell and session check included).
async function openAccount(status: Reply[], routes: Routes = {}) {
    const log = stubApi({
        "GET /api/auth/me": [{ status: 200, body: ME }],
        "GET /api/notifications": [{ status: 200, body: { items: [], unread_count: 0 } }],
        "GET /api/auth/mfa": status,
        ...routes,
    });
    const rendered = renderWithProviders(appRoutes, "/account");
    await screen.findByText(/^Multi-factor sign-in: /);
    return { log, user: userEvent.setup(), ...rendered };
}

// Fills the password, and the code when the form asks for one, and submits.
async function stepUp(user: ReturnType<typeof userEvent.setup>, code?: string) {
    await user.type(screen.getByLabelText("Password"), PASSWORD);
    if (code) await user.type(screen.getByLabelText(CODE_FIELD), code);
    await user.click(screen.getByRole("button", { name: "Continue" }));
}

// The JSON body of the first call of a route.
const bodyOf = (log: { key: string; body: unknown }[], key: string) =>
    log.find((entry) => entry.key === key)?.body;

afterEach(() => {
    vi.unstubAllGlobals();
});

describe("AccountSecurityPage overview", () => {
    it("is linked from the user's name in the header", async () => {
        await openAccount([OFF]);
        expect(screen.getByRole("link", { name: "Ada (a@b.test)" })).toHaveAttribute(
            "href",
            "/account",
        );
        expect(screen.getByRole("heading", { name: "Account security" })).toBeInTheDocument();
    });

    it("offers only turning on while it is off", async () => {
        await openAccount([OFF]);
        expect(screen.getByText("Multi-factor sign-in: off")).toBeInTheDocument();
        expect(
            screen.getByText("Sign in with your password and a code from your phone."),
        ).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Turn on" })).toBeInTheDocument();
        expect(screen.queryByText(/recovery codes? left/)).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Turn off" })).not.toBeInTheDocument();
    });

    it("offers the three changes while it is on", async () => {
        await openAccount([ON]);
        expect(screen.getByText("Multi-factor sign-in: on")).toBeInTheDocument();
        expect(screen.getByText("9 recovery codes left")).toBeInTheDocument();
        for (const name of ["Replace authenticator", "New recovery codes", "Turn off"]) {
            expect(screen.getByRole("button", { name })).toBeInTheDocument();
        }
        expect(screen.queryByText("Create new ones before you run out.")).not.toBeInTheDocument();
    });

    it("gives the reason instead of Turn off when the role needs it", async () => {
        await openAccount([statusReply(true, 10, true)]);
        expect(
            screen.getByText("Your role needs this, so it can't be turned off."),
        ).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Turn off" })).not.toBeInTheDocument();
    });

    it.each([
        [3, "3 recovery codes left"],
        [1, "1 recovery code left"],
        [0, "0 recovery codes left"],
    ])("warns with %i codes left", async (left, text) => {
        await openAccount([statusReply(true, left)]);
        expect(screen.getByText(text)).toBeInTheDocument();
        expect(screen.getByText("Create new ones before you run out.")).toBeInTheDocument();
    });

    it("offers a retry when the status does not load", async () => {
        stubApi({
            "GET /api/auth/me": [{ status: 200, body: ME }],
            "GET /api/auth/mfa": [errorReply(500, "internal.unexpected"), OFF],
        });
        renderWithProviders(appRoutes, "/account");
        await userEvent.setup().click(await screen.findByRole("button", { name: "Retry" }));
        expect(await screen.findByText("Multi-factor sign-in: off")).toBeInTheDocument();
    });
});

describe("AccountSecurityPage changes", () => {
    it("turns on: password, QR code, code, recovery codes", async () => {
        const { log, user } = await openAccount([OFF, statusReply(true, 10)], {
            "POST /api/auth/mfa/enrollment": [ENROLLMENT],
            "POST /api/auth/mfa/enrollment/confirm": [NEW_CODES],
        });
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        // There is no authenticator yet, so no code is asked.
        expect(screen.queryByLabelText(CODE_FIELD)).not.toBeInTheDocument();
        expect(screen.getByLabelText("Password")).toHaveFocus();
        expect(screen.getByText("Your other devices will be signed out.")).toBeInTheDocument();
        await stepUp(user);
        expect(await screen.findByAltText("QR code for your authenticator app")).toBeVisible();
        expect(screen.getByText("JBSW Y3DP EHPK 3PXP")).toBeInTheDocument();
        await user.type(screen.getByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        expect(await screen.findByText(CODES[9] as string)).toBeInTheDocument();
        await user.click(screen.getByLabelText("I saved these codes"));
        await user.click(screen.getByRole("button", { name: "Continue" }));
        expect(await screen.findByText("Multi-factor sign-in: on")).toBeInTheDocument();
        expect(screen.getByText("10 recovery codes left")).toBeInTheDocument();
        expect(bodyOf(log, "POST /api/auth/mfa/enrollment")).toEqual({ password: PASSWORD });
        expect(bodyOf(log, "POST /api/auth/mfa/enrollment/confirm")).toEqual({ code: "123456" });
    });

    it("replaces the authenticator with password and code", async () => {
        const { log, user } = await openAccount([ON], {
            "POST /api/auth/mfa/enrollment": [ENROLLMENT],
            "POST /api/auth/mfa/enrollment/confirm": [NEW_CODES],
        });
        await user.click(screen.getByRole("button", { name: "Replace authenticator" }));
        await stepUp(user, "654321");
        await screen.findByAltText("QR code for your authenticator app");
        expect(bodyOf(log, "POST /api/auth/mfa/enrollment")).toEqual({
            password: PASSWORD,
            code: "654321",
        });
        await user.type(screen.getByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Replace" }));
        expect(await screen.findByText(CODES[0] as string)).toBeInTheDocument();
    });

    it("creates new recovery codes", async () => {
        const { log, user } = await openAccount([ON, statusReply(true, 10)], {
            "POST /api/auth/mfa/recovery-codes": [NEW_CODES],
        });
        await user.click(screen.getByRole("button", { name: "New recovery codes" }));
        expect(screen.getByText(/Your old recovery codes stop working\./)).toBeInTheDocument();
        await stepUp(user, "654321");
        expect(await screen.findByText(CODES[0] as string)).toBeInTheDocument();
        expect(bodyOf(log, "POST /api/auth/mfa/recovery-codes")).toEqual({
            password: PASSWORD,
            code: "654321",
        });
        await user.click(screen.getByLabelText("I saved these codes"));
        await user.click(screen.getByRole("button", { name: "Continue" }));
        expect(await screen.findByText("10 recovery codes left")).toBeInTheDocument();
    });

    it("turns off and says what that means first", async () => {
        const { log, user } = await openAccount([ON, OFF], {
            "POST /api/auth/mfa/disable": [{ status: 204 }],
        });
        await user.click(screen.getByRole("button", { name: "Turn off" }));
        expect(screen.getByText(/You will sign in with your password only\./)).toBeInTheDocument();
        await stepUp(user, "654321");
        expect(await screen.findByText("Multi-factor sign-in: off")).toBeInTheDocument();
        expect(count(log, "POST /api/auth/mfa/disable")).toBe(1);
    });

    it("goes back to the overview on Cancel without a request", async () => {
        const { log, user } = await openAccount([ON]);
        await user.click(screen.getByRole("button", { name: "Turn off" }));
        await user.click(screen.getByRole("button", { name: "Cancel" }));
        expect(screen.getByText("Multi-factor sign-in: on")).toBeInTheDocument();
        expect(log.filter((entry) => entry.key.startsWith("POST"))).toHaveLength(0);
    });

    it("sends one request for a double submit and locks Cancel meanwhile", async () => {
        let answer: (reply: Reply) => void = () => undefined;
        const slow = new Promise<Reply>((resolve) => {
            answer = resolve;
        });
        const { log, user } = await openAccount([ON, OFF], {
            "POST /api/auth/mfa/disable": [slow],
        });
        await user.click(screen.getByRole("button", { name: "Turn off" }));
        await user.type(screen.getByLabelText("Password"), PASSWORD);
        await user.type(screen.getByLabelText(CODE_FIELD), "654321{Enter}{Enter}");
        expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
        answer({ status: 204 });
        expect(await screen.findByText("Multi-factor sign-in: off")).toBeInTheDocument();
        expect(count(log, "POST /api/auth/mfa/disable")).toBe(1);
    });
});

describe("AccountSecurityPage failures", () => {
    it.each<[string, Reply, string]>([
        ["wrong password", errorReply(401, "auth.invalid_credentials"), "Wrong password."],
        ["wrong code", errorReply(401, "auth.mfa_invalid_code"), WRONG_CODE],
        [
            "lock",
            errorReply(429, "auth.mfa_locked", { "Retry-After": "300" }),
            "Too many wrong codes. Try again in 5 minutes.",
        ],
        [
            "limit",
            errorReply(429, "auth.too_many_attempts", { "Retry-After": "60" }),
            "Too many attempts. Try again in 1 minute.",
        ],
        [
            "server failure",
            errorReply(503, "dependency.database_conflict"),
            "Something went wrong. Please try again.",
        ],
    ])("keeps the form after a %s", async (_, reply, message) => {
        const { user } = await openAccount([ON], { "POST /api/auth/mfa/disable": [reply] });
        await user.click(screen.getByRole("button", { name: "Turn off" }));
        await stepUp(user, "654321");
        expect(await screen.findByRole("alert")).toHaveTextContent(message);
        expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
    });

    it("empties and focuses the field that was wrong", async () => {
        const { user } = await openAccount([ON], {
            "POST /api/auth/mfa/disable": [
                errorReply(401, "auth.invalid_credentials"),
                errorReply(401, "auth.mfa_invalid_code"),
            ],
        });
        await user.click(screen.getByRole("button", { name: "Turn off" }));
        await stepUp(user, "654321");
        await waitFor(() => expect(screen.getByLabelText("Password")).toHaveFocus());
        expect(screen.getByLabelText("Password")).toHaveValue("");
        expect(screen.getByLabelText(CODE_FIELD)).toHaveValue("654321");
        await stepUp(user);
        await waitFor(() => expect(screen.getByLabelText(CODE_FIELD)).toHaveFocus());
        expect(screen.getByLabelText(CODE_FIELD)).toHaveValue("");
        expect(screen.getByLabelText("Password")).toHaveValue(PASSWORD);
    });

    it("asks for what is missing without a request", async () => {
        const { log, user } = await openAccount([ON]);
        await user.click(screen.getByRole("button", { name: "Turn off" }));
        await user.click(screen.getByRole("button", { name: "Continue" }));
        expect(screen.getByRole("alert")).toHaveTextContent("Enter your password and a code.");
        expect(count(log, "POST /api/auth/mfa/disable")).toBe(0);
    });

    it("returns to the overview with the reason when the setup timed out", async () => {
        const { user } = await openAccount([OFF], {
            "POST /api/auth/mfa/enrollment": [ENROLLMENT],
            "POST /api/auth/mfa/enrollment/confirm": [
                errorReply(409, "auth.mfa_enrollment_expired"),
            ],
        });
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        await stepUp(user);
        await user.type(await screen.findByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        expect(
            await screen.findByText(
                "The setup timed out or had too many wrong codes. Start again.",
            ),
        ).toBeInTheDocument();
        expect(screen.getByText("Multi-factor sign-in: off")).toBeInTheDocument();
    });

    it.each(["auth.mfa_state_changed", "auth.mfa_required"])(
        "loads the status again after %s",
        async (code) => {
            const { log, user } = await openAccount([ON, statusReply(true, 9, true)], {
                "POST /api/auth/mfa/disable": [errorReply(409, code)],
            });
            await user.click(screen.getByRole("button", { name: "Turn off" }));
            await stepUp(user, "654321");
            expect(
                await screen.findByText("Your role needs this, so it can't be turned off."),
            ).toBeInTheDocument();
            expect(screen.getByText("Your sign-in settings have changed.")).toBeInTheDocument();
            expect(count(log, "GET /api/auth/mfa")).toBe(2);
        },
    );

    it("goes to the sign-in page when another device ended the session", async () => {
        const { router, user } = await openAccount([ON], {
            "GET /api/auth/me": [{ status: 200, body: ME }, { status: 401 }],
            "POST /api/auth/mfa/disable": [errorReply(401, "auth.not_authenticated")],
        });
        await user.click(screen.getByRole("button", { name: "Turn off" }));
        await stepUp(user, "654321");
        await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    });

    it("shows the current state when another tab changed the same session", async () => {
        const { router, user } = await openAccount([ON, statusReply(true, 10)], {
            "POST /api/auth/mfa/disable": [errorReply(401, "auth.not_authenticated")],
        });
        await user.click(screen.getByRole("button", { name: "Turn off" }));
        await stepUp(user, "654321");
        // The cookie already holds the other tab's new token, so the user is still signed in.
        expect(await screen.findByText("10 recovery codes left")).toBeInTheDocument();
        expect(screen.getByText("Your sign-in settings have changed.")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/account");
    });

    it("goes to the sign-in page when the session ended during a setup", async () => {
        const { router, user } = await openAccount([OFF], {
            "GET /api/auth/me": [{ status: 200, body: ME }, { status: 401 }],
            "POST /api/auth/mfa/enrollment": [ENROLLMENT],
            "POST /api/auth/mfa/enrollment/confirm": [errorReply(401, "auth.not_authenticated")],
        });
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        await stepUp(user);
        await user.type(await screen.findByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    });

    it("stays signed in when a background request fails during a change", async () => {
        const { queryClient, router, user } = await openAccount([ON], {
            "GET /api/notifications": [
                { status: 200, body: { items: [], unread_count: 0 } },
                errorReply(401, "auth.not_authenticated"),
            ],
            "POST /api/auth/mfa/recovery-codes": [NEW_CODES],
        });
        await user.click(screen.getByRole("button", { name: "New recovery codes" }));
        await queryClient.refetchQueries({ queryKey: ["notifications"] });
        await stepUp(user, "654321");
        expect(await screen.findByText(CODES[0] as string)).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/account");
    });
});

describe("AccountSecurityPage secrets", () => {
    it("forgets the key and the codes when the page is left, and never caches them", async () => {
        const { queryClient, router, user } = await openAccount([OFF, ON, statusReply(true, 7)], {
            "POST /api/auth/mfa/enrollment": [ENROLLMENT],
            "POST /api/auth/mfa/enrollment/confirm": [NEW_CODES],
        });
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        await stepUp(user);
        await user.type(await screen.findByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        await screen.findByText(CODES[0] as string);
        const kept =
            JSON.stringify(
                queryClient
                    .getQueryCache()
                    .getAll()
                    .map((query) => query.state.data),
            ) +
            JSON.stringify({ ...localStorage }) +
            JSON.stringify({ ...sessionStorage });
        for (const value of [PASSWORD, SECRET, "123456", CODES[0] as string]) {
            expect(kept).not.toContain(value);
        }
        expect(queryClient.getMutationCache().getAll()).toHaveLength(0);
        await router.navigate("/");
        // Wait until the page is really gone; two navigations in a row would keep it mounted.
        await screen.findByText("Nothing here yet");
        await router.navigate("/account");
        const main = await screen.findByRole("main");
        // Loaded again on opening, since another device may have changed it.
        expect(await within(main).findByText("7 recovery codes left")).toBeInTheDocument();
        expect(screen.queryByText(CODES[0] as string)).not.toBeInTheDocument();
    });
});
