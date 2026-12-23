import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../../lib/queryClient";
import { renderWithProviders } from "../../test/renderWithProviders";
import { count, errorReply, stubApi, type Reply } from "../../test/stubApi";
import { LoginPage } from "./LoginPage";
import { NewPasswordStep } from "./NewPasswordStep";

const TEMPORARY = "mango-river-42";
const CHOSEN = "chosen-never-cached";
const ME = {
    user: { id: "0190a000-0000-7000-8000-000000000001", username: "ada", display_name: "Ada" },
    org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
    roles: ["owner"],
    permissions: { "job.view": "all" },
};
const LOGIN = "POST /api/auth/login";
const CHOOSE = "POST /api/auth/new-password";
const NEW_PASSWORD_STEP = { status: 200, body: { status: "new_password" } };
const SIGNED_IN = { status: 200, body: { status: "signed_in", me: ME } };

const ROUTES = [
    { path: "/login", element: <LoginPage /> },
    { path: "/", element: <p>Home page</p> },
    { path: "/jobs", element: <p>Jobs page</p> },
];

// Signs in with the temporary password and waits for the new step.
async function reachStep(user = userEvent.setup()) {
    await user.type(screen.getByLabelText("Username"), "ada");
    await user.type(screen.getByLabelText("Password"), TEMPORARY);
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByRole("heading", { name: "Choose your password" });
    return user;
}

// Stubs the sign-in, renders the page and walks to the new step.
async function openStep(replies: (Reply | Promise<Reply>)[] = [SIGNED_IN], path = "/login") {
    const log = stubApi({ [LOGIN]: [NEW_PASSWORD_STEP], [CHOOSE]: replies });
    const rendered = renderWithProviders(ROUTES, path);
    const user = await reachStep();
    return { log, user, ...rendered };
}

const newField = () => screen.getByLabelText("New password");
const repeatField = () => screen.getByLabelText("Repeat new password");

// Fills both fields and presses Continue.
async function choose(
    user: ReturnType<typeof userEvent.setup>,
    password: string,
    repeat = password,
) {
    if (password) await user.type(newField(), password);
    if (repeat) await user.type(repeatField(), repeat);
    await user.click(screen.getByRole("button", { name: "Continue" }));
}

// A logged value with everything nested in it, including what an Error hides from JSON.
function serialize(value: unknown): string {
    const withErrors = (_key: string, item: unknown) =>
        item instanceof Error
            ? { ...item, message: item.message, stack: item.stack, cause: item.cause }
            : item;
    return JSON.stringify(value, withErrors) ?? String(value);
}

describe("LoginPage new password step", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    it("asks for the new password twice and focuses the heading", async () => {
        await openStep();
        expect(screen.getByRole("heading", { name: "Choose your password" })).toHaveFocus();
        expect(
            screen.getByText("Your temporary password worked. Choose your own to continue."),
        ).toBeInTheDocument();
        for (const field of [newField(), repeatField()]) {
            expect(field).toHaveAttribute("type", "password");
            expect(field).toHaveAttribute("autocomplete", "new-password");
        }
        expect(newField()).toHaveAccessibleDescription("At least 8 characters.");
    });

    it("signs in with the chosen password and follows ?next=", async () => {
        const { log, user, queryClient } = await openStep([SIGNED_IN], "/login?next=%2Fjobs");
        await choose(user, CHOSEN);
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
        expect(log.find((entry) => entry.key === CHOOSE)?.body).toEqual({
            new_password: CHOSEN,
        });
        expect(queryClient.getQueryData(["me"])).toMatchObject({ roles: ["owner"] });
    });

    it.each([
        ["mfa_code", { status: "mfa_code" }, "Enter your code"],
        [
            "mfa_setup",
            {
                status: "mfa_setup",
                secret: "JBSWY3DPEHPK3PXP",
                qr_data_uri: "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=",
            },
            "Set up your authenticator app",
        ],
    ])("goes on to the step of a %s answer", async (_status, body, heading) => {
        const { user, queryClient } = await openStep([{ status: 200, body }]);
        await choose(user, CHOSEN);
        expect(await screen.findByRole("heading", { name: heading })).toBeInTheDocument();
        expect(screen.queryByLabelText("New password")).not.toBeInTheDocument();
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
    });

    it.each([
        ["nothing", ""],
        ["seven characters", "1234567"],
        // Eight UTF-16 units but four characters, which is how the server counts.
        ["four emoji", "\u{1F600}".repeat(4)],
    ])("catches %s as too short without a request", async (_name, password) => {
        const { log, user } = await openStep();
        await choose(user, password);
        expect(await screen.findByRole("alert")).toHaveTextContent("At least 8 characters.");
        expect(newField()).toHaveAttribute("aria-invalid", "true");
        expect(newField()).toHaveFocus();
        expect(repeatField()).not.toHaveAttribute("aria-invalid");
        expect(count(log, CHOOSE)).toBe(0);
    });

    it("accepts exactly eight characters", async () => {
        const { log, user } = await openStep();
        await choose(user, "12345678");
        await screen.findByText("Home page");
        expect(count(log, CHOOSE)).toBe(1);
    });

    it("catches 1025 characters as too long without a request", async () => {
        const { log, user } = await openStep();
        // Pasted: typing this many characters one by one is slow.
        await user.click(newField());
        await user.paste("a".repeat(1025));
        await user.click(repeatField());
        await user.paste("a".repeat(1025));
        await user.click(screen.getByRole("button", { name: "Continue" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("At most 1024 characters.");
        expect(newField()).toHaveAttribute("aria-invalid", "true");
        expect(newField()).toHaveFocus();
        expect(newField()).toHaveValue("a".repeat(1025));
        expect(newField()).not.toHaveAttribute("maxlength");
        expect(count(log, CHOOSE)).toBe(0);
    });

    it("accepts exactly 1024 characters, counted as the server counts them", async () => {
        const { log, user } = await openStep();
        // 2048 UTF-16 units but 1024 characters.
        const longest = "\u{1F600}".repeat(1024);
        await user.click(newField());
        await user.paste(longest);
        await user.click(repeatField());
        await user.paste(longest);
        await user.click(screen.getByRole("button", { name: "Continue" }));
        await screen.findByText("Home page");
        expect(count(log, CHOOSE)).toBe(1);
    });

    it.each([
        ["too short", "1234567", "1234567"],
        ["not matching", CHOSEN, `${CHOSEN}x`],
    ])("announces the error again when %s twice", async (_name, password, repeat) => {
        const { user } = await openStep();
        await choose(user, password, repeat);
        const first = screen.getByRole("alert");
        await user.click(screen.getByRole("button", { name: "Continue" }));
        // A new element is what a screen reader announces again.
        const second = screen.getByRole("alert");
        expect(second).not.toBe(first);
        expect(second).toHaveTextContent(first.textContent ?? "");
    });

    it("goes back to an empty password form from Back to sign in", async () => {
        const { log, user } = await openStep();
        await user.type(newField(), CHOSEN);
        await user.click(screen.getByRole("button", { name: "Back to sign in" }));
        expect(screen.getByRole("heading", { name: "Sign in to OpenFlow" })).toHaveFocus();
        expect(screen.getByLabelText("Username")).toHaveValue("");
        expect(screen.getByLabelText("Password")).toHaveValue("");
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
        expect(count(log, CHOOSE)).toBe(0);
    });

    it("catches two different passwords without a request", async () => {
        const { log, user } = await openStep();
        await choose(user, CHOSEN, `${CHOSEN}x`);
        expect(await screen.findByRole("alert")).toHaveTextContent("The passwords do not match.");
        expect(repeatField()).toHaveAttribute("aria-invalid", "true");
        expect(repeatField()).toHaveAccessibleDescription("The passwords do not match.");
        expect(repeatField()).toHaveFocus();
        expect(newField()).not.toHaveAttribute("aria-invalid");
        expect(count(log, CHOOSE)).toBe(0);
    });

    it.each([
        ["request.validation_error", "At least 8 characters."],
        ["user.password_unchanged", "Choose a password that differs from the temporary one."],
    ])("keeps the form after %s, emptied for another try", async (code, message) => {
        const { log, user } = await openStep([errorReply(422, code), SIGNED_IN]);
        await choose(user, CHOSEN);
        expect(await screen.findByRole("alert")).toHaveTextContent(message);
        expect(newField()).toHaveValue("");
        expect(repeatField()).toHaveValue("");
        expect(newField()).toHaveAttribute("aria-invalid", "true");
        expect(newField()).toHaveAccessibleDescription(new RegExp(message.replace(".", "\\.")));
        await waitFor(() => expect(newField()).toHaveFocus());
        await choose(user, "another-password");
        expect(await screen.findByText("Home page")).toBeInTheDocument();
        expect(count(log, CHOOSE)).toBe(2);
    });

    it("keeps the form and says when to try again after too many attempts", async () => {
        const blocked = errorReply(429, "auth.too_many_attempts", { "Retry-After": "120" });
        const { user } = await openStep([blocked]);
        await choose(user, CHOSEN);
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Too many attempts. Try again in 2 minutes.",
        );
        expect(newField()).toHaveValue(CHOSEN);
        expect(newField()).not.toHaveAttribute("aria-invalid");
    });

    it("keeps what was typed after a server fault and can send it again", async () => {
        const { user } = await openStep([errorReply(500, "internal.unexpected"), SIGNED_IN]);
        await choose(user, CHOSEN);
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Something went wrong. Please try again.",
        );
        expect(newField()).toHaveValue(CHOSEN);
        expect(newField()).not.toHaveAttribute("aria-invalid");
        await user.click(screen.getByRole("button", { name: "Continue" }));
        expect(await screen.findByText("Home page")).toBeInTheDocument();
    });

    it.each([
        ["auth.login_challenge_invalid", "Your sign-in timed out. Enter your password again."],
        // The temporary password ran out between the two steps.
        ["auth.invalid_credentials", "Wrong username or password."],
    ])("returns to the password step after %s", async (code, message) => {
        const { user } = await openStep([errorReply(401, code)]);
        await choose(user, CHOSEN);
        expect(await screen.findByRole("alert")).toHaveTextContent(message);
        expect(screen.getByRole("heading", { name: "Sign in to OpenFlow" })).toHaveFocus();
        expect(screen.getByLabelText("Password")).toHaveValue("");
        expect(screen.queryByLabelText("New password")).not.toBeInTheDocument();
    });

    it("sends one request for a double submit, under Strict Mode", async () => {
        let release!: (reply: Reply) => void;
        const slow = new Promise<Reply>((resolve) => {
            release = resolve;
        });
        const log = stubApi({ [LOGIN]: [NEW_PASSWORD_STEP], [CHOOSE]: [slow] });
        render(
            <StrictMode>
                <QueryClientProvider client={createQueryClient()}>
                    <RouterProvider
                        router={createMemoryRouter(ROUTES, { initialEntries: ["/login"] })}
                    />
                </QueryClientProvider>
            </StrictMode>,
        );
        const user = await reachStep();
        await user.type(newField(), CHOSEN);
        await user.type(repeatField(), `${CHOSEN}{Enter}{Enter}`);
        const button = screen.getByRole("button", { name: "Checking..." });
        expect(button).toBeDisabled();
        expect(newField()).toHaveAttribute("readonly");
        expect(repeatField()).toHaveAttribute("readonly");
        expect(screen.getByRole("button", { name: "Back to sign in" })).toBeDisabled();
        await user.click(button);
        release(SIGNED_IN);
        expect(await screen.findByText("Home page")).toBeInTheDocument();
        expect(count(log, CHOOSE)).toBe(1);
    });

    it("keeps both passwords out of the caches, storage, URL and console", async () => {
        const logged = (["log", "info", "warn", "error", "debug"] as const).map((level) =>
            vi.spyOn(console, level),
        );
        const { user, queryClient, router } = await openStep([
            errorReply(422, "user.password_unchanged"),
            SIGNED_IN,
        ]);
        // Everything that outlives the step, as one string.
        const held = () =>
            JSON.stringify([
                queryClient
                    .getQueryCache()
                    .getAll()
                    .map((query) => [query.queryKey, query.state.data, query.state.error]),
                queryClient
                    .getMutationCache()
                    .getAll()
                    .map((mutation) => [mutation.state.variables, mutation.state.data]),
                { ...localStorage },
                { ...sessionStorage },
                router.state.location,
                logged.map((spy) => spy.mock.calls.map((call) => call.map(serialize))),
            ]);
        await choose(user, CHOSEN);
        await screen.findByRole("alert");
        expect(held()).not.toContain(CHOSEN);
        await choose(user, CHOSEN);
        await screen.findByText("Home page");
        expect(held()).not.toContain(CHOSEN);
        expect(held()).not.toContain(TEMPORARY);
        expect(queryClient.getMutationCache().getAll()).toHaveLength(0);
    });
});

describe("NewPasswordStep", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it("empties both fields when the step is done", async () => {
        stubApi({ [CHOOSE]: [SIGNED_IN] });
        const onResult = vi.fn();
        render(<NewPasswordStep onResult={onResult} onRestart={vi.fn()} onBack={vi.fn()} />);
        await choose(userEvent.setup(), CHOSEN);
        await waitFor(() => expect(onResult).toHaveBeenCalledWith(SIGNED_IN.body));
        await waitFor(() => expect(newField()).toHaveValue(""));
        expect(repeatField()).toHaveValue("");
    });
});
