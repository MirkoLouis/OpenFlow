import { QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../../lib/queryClient";
import { renderWithProviders } from "../../test/renderWithProviders";
import { LoginPage } from "./LoginPage";

const PASSWORD = "pw-never-cached";
const SECRET = "JBSWY3DPEHPK3PXP";
const CODES = Array.from({ length: 10 }, (_, index) => `RCVR-000${index}-ZZZZ-YYYY`);
const ME = {
    user: { id: "0190a000-0000-7000-8000-000000000001", email: "a@b.test", display_name: "Ada" },
    org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
    roles: ["owner"],
    permissions: { "job.view": "all" },
};
const SETUP_ANSWER = {
    status: "mfa_setup",
    secret: SECRET,
    qr_data_uri: "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=",
};

type Reply = { status: number; body?: unknown; headers?: Record<string, string> };
type RequestLog = { key: string; body: unknown }[];

const errorReply = (status: number, code: string, headers?: Record<string, string>): Reply => ({
    status,
    body: { error: { code, message: "server text", details: null } },
    headers,
});

// Stubs fetch by "METHOD /path"; replies (or promises of them) are consumed in order, the last
// repeats, and unknown routes answer 404. Returns the log of requests with their JSON bodies.
function stubApi(routes: Record<string, (Reply | Promise<Reply>)[]>): RequestLog {
    const counters: Record<string, number> = {};
    const log: RequestLog = [];
    vi.stubGlobal(
        "fetch",
        vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
            const key = `${init?.method ?? "GET"} ${String(input).split("?")[0]}`;
            log.push({ key, body: typeof init?.body === "string" ? JSON.parse(init.body) : null });
            const replies = routes[key];
            if (!replies) return new Response(null, { status: 404 });
            const index = Math.min(counters[key] ?? 0, replies.length - 1);
            counters[key] = (counters[key] ?? 0) + 1;
            const reply = await replies[index];
            if (!reply) return new Response(null, { status: 404 });
            const text = reply.body === undefined ? null : JSON.stringify(reply.body);
            return new Response(text, { status: reply.status, headers: reply.headers });
        }),
    );
    return log;
}

const count = (log: RequestLog, key: string) => log.filter((entry) => entry.key === key).length;
const CODE_STEP = { status: 200, body: { status: "mfa_code" } };

// Renders the login route plus landing routes.
function renderLogin(initialPath = "/login") {
    return renderWithProviders(
        [
            { path: "/login", element: <LoginPage /> },
            { path: "/", element: <p>Home page</p> },
            { path: "/jobs", element: <p>Jobs page</p> },
        ],
        initialPath,
    );
}

// Types the password and submits; leaves the page on whatever step the server asks for.
async function passPasswordStep(user = userEvent.setup()) {
    await user.type(screen.getByLabelText("Email"), "a@b.test");
    await user.type(screen.getByLabelText("Password"), PASSWORD);
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    return user;
}

describe("LoginPage code step", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it("replaces the password form and the sample accounts with a focused code field", async () => {
        stubApi({
            "GET /api/demo": [{ status: 200, body: { password: "x", inbox_url: "http://x.test" } }],
            "POST /api/auth/login": [CODE_STEP],
        });
        renderLogin();
        await screen.findByRole("region", { name: "Sample accounts" });
        await passPasswordStep();
        expect(await screen.findByRole("heading", { name: "Enter your code" })).toBeVisible();
        const field = screen.getByLabelText("6-digit code");
        expect(field).toHaveFocus();
        expect(field).toHaveAttribute("autocomplete", "one-time-code");
        expect(field).toHaveAttribute("inputmode", "numeric");
        expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
        expect(screen.queryByRole("region", { name: "Sample accounts" })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Start the tour" })).not.toBeInTheDocument();
    });

    it("keeps focus on the code field under React Strict Mode", async () => {
        stubApi({ "POST /api/auth/login": [CODE_STEP] });
        const router = createMemoryRouter([{ path: "/login", element: <LoginPage /> }], {
            initialEntries: ["/login"],
        });
        render(
            <StrictMode>
                <QueryClientProvider client={createQueryClient()}>
                    <RouterProvider router={router} />
                </QueryClientProvider>
            </StrictMode>,
        );
        await passPasswordStep();
        await screen.findByRole("heading", { name: "Enter your code" });
        expect(screen.getByLabelText("6-digit code")).toHaveFocus();
    });

    it("signs in with the code, sends it as typed and follows ?next=", async () => {
        const log = stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [{ status: 200, body: ME }],
        });
        const { queryClient } = renderLogin("/login?next=%2Fjobs");
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "123 456");
        await user.click(screen.getByRole("button", { name: "Sign in" }));
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
        expect(log.find((entry) => entry.key === "POST /api/auth/mfa/verify")?.body).toEqual({
            code: "123 456",
        });
        expect(queryClient.getQueryData(["me"])).toMatchObject({ roles: ["owner"] });
    });

    it("switches to a recovery code field and back", async () => {
        stubApi({ "POST /api/auth/login": [CODE_STEP] });
        renderLogin();
        const user = await passPasswordStep();
        await screen.findByLabelText("6-digit code");
        await user.click(screen.getByRole("button", { name: "Use a recovery code" }));
        const recovery = screen.getByLabelText("Recovery code");
        expect(recovery).toHaveAttribute("type", "text");
        expect(recovery).not.toHaveAttribute("inputmode", "numeric");
        expect(recovery).toHaveFocus();
        await user.click(screen.getByRole("button", { name: "Use an authenticator code" }));
        expect(screen.getByLabelText("6-digit code")).toHaveFocus();
    });

    it("sends a recovery code with its case and spaces", async () => {
        const log = stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [{ status: 200, body: ME }],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.click(await screen.findByRole("button", { name: "Use a recovery code" }));
        await user.type(screen.getByLabelText("Recovery code"), "abcd efgh-jklm");
        await user.click(screen.getByRole("button", { name: "Sign in" }));
        await screen.findByText("Home page");
        expect(log.find((entry) => entry.key === "POST /api/auth/mfa/verify")?.body).toEqual({
            code: "abcd efgh-jklm",
        });
    });

    it("Back to sign in returns to an empty password form", async () => {
        stubApi({ "POST /api/auth/login": [CODE_STEP] });
        renderLogin();
        const user = await passPasswordStep();
        await user.click(await screen.findByRole("button", { name: "Back to sign in" }));
        expect(screen.getByLabelText("Password")).toHaveValue("");
        expect(screen.getByLabelText("Email")).toHaveValue("");
    });

    it("a wrong code keeps the step, clears the field and focuses it", async () => {
        stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [errorReply(401, "auth.mfa_invalid_code")],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "000000");
        await user.click(screen.getByRole("button", { name: "Sign in" }));
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "That code did not work. Check that your phone's clock is right, and try the newest code.",
        );
        const field = screen.getByLabelText("6-digit code");
        expect(field).toHaveValue("");
        await waitFor(() => expect(field).toHaveFocus());
    });

    it("says when a locked account may try again, in minutes rounded up", async () => {
        stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [
                errorReply(429, "auth.mfa_locked", { "Retry-After": "301" }),
            ],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "000000");
        await user.click(screen.getByRole("button", { name: "Sign in" }));
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Too many wrong codes. Try again in 6 minutes.",
        );
    });

    it("a locked account without Retry-After says later", async () => {
        stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [errorReply(429, "auth.mfa_locked")],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "000000");
        await user.click(screen.getByRole("button", { name: "Sign in" }));
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Too many wrong codes. Try again later.",
        );
    });

    it("an invalid challenge returns to an empty password form with the reason", async () => {
        stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [errorReply(401, "auth.login_challenge_invalid")],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "123456");
        await user.click(screen.getByRole("button", { name: "Sign in" }));
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Your sign-in timed out. Enter your password again.",
        );
        expect(screen.getByLabelText("Password")).toHaveValue("");
        expect(screen.queryByLabelText("6-digit code")).not.toBeInTheDocument();
    });

    it("Enter twice on the code sends one request and ends signed in", async () => {
        let release!: (reply: Reply) => void;
        const slow = new Promise<Reply>((resolve) => {
            release = resolve;
        });
        const log = stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [slow],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "123456{Enter}{Enter}");
        release({ status: 200, body: ME });
        expect(await screen.findByText("Home page")).toBeInTheDocument();
        expect(count(log, "POST /api/auth/mfa/verify")).toBe(1);
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("does not submit an empty code", async () => {
        const log = stubApi({ "POST /api/auth/login": [CODE_STEP] });
        renderLogin();
        const user = await passPasswordStep();
        await user.click(await screen.findByRole("button", { name: "Sign in" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("Enter your code.");
        expect(count(log, "POST /api/auth/mfa/verify")).toBe(0);
    });
});

describe("LoginPage password step answers", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it("says in minutes when the password limiter sends Retry-After", async () => {
        stubApi({
            "POST /api/auth/login": [
                errorReply(429, "auth.too_many_attempts", { "Retry-After": "120" }),
            ],
        });
        renderLogin();
        await passPasswordStep();
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Too many attempts. Try again in 2 minutes.",
        );
    });
});

describe("LoginPage setup and recovery code steps", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    // Walks password -> setup answer and returns the user event handle.
    async function reachSetup(extra: Record<string, (Reply | Promise<Reply>)[]> = {}) {
        const log = stubApi({
            "POST /api/auth/login": [{ status: 200, body: SETUP_ANSWER }],
            "POST /api/auth/mfa/setup": [{ status: 200, body: { me: ME, recovery_codes: CODES } }],
            ...extra,
        });
        const rendered = renderLogin("/login?next=%2Fjobs");
        const user = await passPasswordStep();
        await screen.findByRole("heading", { name: "Set up your authenticator app" });
        return { log, user, ...rendered };
    }

    it("shows the QR image, the secret in groups of four and a code field", async () => {
        await reachSetup();
        const image = screen.getByRole("img", { name: "QR code for your authenticator app" });
        expect(image).toHaveAttribute("src", SETUP_ANSWER.qr_data_uri);
        expect(screen.getByText("JBSW Y3DP EHPK 3PXP")).toBeInTheDocument();
        expect(screen.getByLabelText("Code from your app")).toHaveAttribute(
            "autocomplete",
            "one-time-code",
        );
        expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    });

    it("does not render a QR source that is not an image data URI", async () => {
        stubApi({
            "POST /api/auth/login": [
                {
                    status: 200,
                    body: { ...SETUP_ANSWER, qr_data_uri: "javascript:alert(1)" },
                },
            ],
        });
        renderLogin();
        await passPasswordStep();
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Something went wrong. Please try again.",
        );
        expect(screen.queryByRole("img")).not.toBeInTheDocument();
    });

    it("keeps the recovery codes on screen, signed in but not leaving, until Continue", async () => {
        const { log, user, queryClient, router } = await reachSetup();
        await user.type(screen.getByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        expect(
            await screen.findByRole("heading", { name: "Save your recovery codes" }),
        ).toBeVisible();
        expect(
            screen.getByText("Each works once, if you lose your phone. They are not shown again."),
        ).toBeInTheDocument();
        for (const code of CODES) expect(screen.getByText(code)).toBeInTheDocument();
        const proceed = screen.getByRole("button", { name: "Continue" });
        expect(proceed).toBeDisabled();
        // The session cookie exists, but nothing may leave the step or refetch me.
        expect(router.state.location.pathname).toBe("/login");
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
        expect(count(log, "GET /api/auth/me")).toBe(0);
        await user.click(screen.getByRole("checkbox", { name: "I saved these codes" }));
        expect(proceed).toBeEnabled();
        await user.click(proceed);
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
        expect(queryClient.getQueryData(["me"])).toMatchObject({ roles: ["owner"] });
    });

    it("a wrong first code keeps the setup step and clears the field", async () => {
        const { user } = await reachSetup({
            "POST /api/auth/mfa/setup": [errorReply(401, "auth.mfa_invalid_code")],
        });
        await user.type(screen.getByLabelText("Code from your app"), "000000");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("That code did not work.");
        expect(screen.getByLabelText("Code from your app")).toHaveValue("");
        expect(screen.getByLabelText("Code from your app")).toHaveFocus();
    });

    it("a timed-out setup returns to the password step", async () => {
        const { user } = await reachSetup({
            "POST /api/auth/mfa/setup": [errorReply(401, "auth.login_challenge_invalid")],
        });
        await user.type(screen.getByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Your sign-in timed out. Enter your password again.",
        );
        expect(screen.getByLabelText("Password")).toHaveValue("");
    });

    it("shows no Copy button without navigator.clipboard and downloads all ten codes", async () => {
        let blob: Blob | undefined;
        vi.stubGlobal("URL", {
            ...URL,
            createObjectURL: (made: Blob) => {
                blob = made;
                return "blob:codes";
            },
            revokeObjectURL: vi.fn(),
        });
        vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
        const { user } = await reachSetup();
        // After setup(): user-event installs its own clipboard stub on the navigator.
        vi.stubGlobal("navigator", { ...window.navigator, clipboard: undefined });
        await user.type(screen.getByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        await screen.findByRole("heading", { name: "Save your recovery codes" });
        expect(screen.queryByRole("button", { name: "Copy" })).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Download" }));
        const text = (await blob?.text()) ?? "";
        expect(text.split("\n")[0]).toBe("OpenFlow recovery codes");
        for (const code of CODES) expect(text.split("\n")).toContain(code);
        expect(text).not.toContain(PASSWORD);
        expect(text).not.toContain(SECRET);
        vi.restoreAllMocks();
    });

    it("copies the codes when the clipboard exists and survives a refusal", async () => {
        const writeText = vi
            .fn()
            .mockResolvedValueOnce(undefined)
            .mockRejectedValueOnce(new Error("no"));
        const { user } = await reachSetup();
        vi.stubGlobal("navigator", { ...window.navigator, clipboard: { writeText } });
        await user.type(screen.getByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        await screen.findByRole("heading", { name: "Save your recovery codes" });
        await user.click(screen.getByRole("button", { name: "Copy" }));
        expect(writeText).toHaveBeenCalledWith(CODES.join("\n"));
        expect(await screen.findByText("Copied")).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Copy" }));
        expect(
            await screen.findByText("Could not copy. Select the codes and copy them."),
        ).toBeInTheDocument();
    });

    it("leaves neither the password, the secret nor the codes in any cache or storage", async () => {
        const { user, queryClient } = await reachSetup();
        await user.type(screen.getByLabelText("Code from your app"), "123456");
        await user.click(screen.getByRole("button", { name: "Turn on" }));
        await screen.findByRole("heading", { name: "Save your recovery codes" });
        await user.click(screen.getByRole("checkbox", { name: "I saved these codes" }));
        await user.click(screen.getByRole("button", { name: "Continue" }));
        await screen.findByText("Jobs page");
        const held = JSON.stringify([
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
        ]);
        for (const secret of [PASSWORD, SECRET, "123456", ...CODES]) {
            expect(held).not.toContain(secret);
        }
        expect(queryClient.getMutationCache().getAll()).toHaveLength(0);
    });
});

// A reply the test settles by hand, so a request can be held open.
function held() {
    let release!: (reply: Reply) => void;
    let fail!: () => void;
    const promise = new Promise<Reply>((resolve, reject) => {
        release = resolve;
        fail = () => reject(new TypeError("Failed to fetch"));
    });
    // The fetch stub observes the rejection; keep an early one from being "unhandled".
    promise.catch(() => undefined);
    return { promise, release, fail };
}

// Like renderLogin, inside StrictMode.
function renderLoginStrict() {
    const queryClient = createQueryClient();
    const router = createMemoryRouter(
        [
            { path: "/login", element: <LoginPage /> },
            { path: "/", element: <p>Home page</p> },
        ],
        { initialEntries: ["/login"] },
    );
    render(
        <StrictMode>
            <QueryClientProvider client={queryClient}>
                <RouterProvider router={router} />
            </QueryClientProvider>
        </StrictMode>,
    );
    return { router, queryClient };
}

const WRONG_CODE = errorReply(401, "auth.mfa_invalid_code");

describe("LoginPage requests in flight", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it("Back and the toggle stay off while /verify runs and return after a wrong code", async () => {
        const verify = held();
        stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [verify.promise],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "123456{Enter}");
        expect(screen.getByRole("button", { name: "Back to sign in" })).toBeDisabled();
        expect(screen.getByRole("button", { name: "Use a recovery code" })).toBeDisabled();
        verify.release(WRONG_CODE);
        await screen.findByRole("alert");
        await waitFor(() =>
            expect(screen.getByRole("button", { name: "Back to sign in" })).toBeEnabled(),
        );
        expect(screen.getByRole("button", { name: "Use a recovery code" })).toBeEnabled();
    });

    it("Back and the toggle return after a network failure of /verify", async () => {
        const verify = held();
        stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [verify.promise],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "123456{Enter}");
        expect(screen.getByRole("button", { name: "Back to sign in" })).toBeDisabled();
        verify.fail();
        await screen.findByRole("alert");
        await waitFor(() =>
            expect(screen.getByRole("button", { name: "Back to sign in" })).toBeEnabled(),
        );
        expect(screen.getByRole("button", { name: "Use a recovery code" })).toBeEnabled();
    });

    it("keeps typed text in a read-only field while /verify runs", async () => {
        const verify = held();
        stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [verify.promise],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "123 456{Enter}");
        const field = screen.getByLabelText("6-digit code");
        expect(field).toHaveAttribute("readonly");
        expect(field).toHaveValue("123 456");
        verify.release(WRONG_CODE);
        await screen.findByRole("alert");
    });

    it("links the error to the code field", async () => {
        stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [WRONG_CODE],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "000000{Enter}");
        await screen.findByRole("alert");
        const field = screen.getByLabelText("6-digit code");
        expect(field).toHaveAttribute("aria-invalid", "true");
        expect(field).toHaveAccessibleDescription(/That code did not work/);
        expect(field).toHaveAccessibleDescription(/authenticator app/);
    });

    it("Back stays off while /setup runs; a held success still ends on the ten codes", async () => {
        const setup = held();
        stubApi({
            "POST /api/auth/login": [{ status: 200, body: SETUP_ANSWER }],
            "POST /api/auth/mfa/setup": [setup.promise],
        });
        const { router } = renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("Code from your app"), "123456{Enter}");
        expect(screen.getByRole("button", { name: "Back to sign in" })).toBeDisabled();
        setup.release({ status: 200, body: { me: ME, recovery_codes: CODES } });
        await screen.findByRole("heading", { name: "Save your recovery codes" });
        for (const code of CODES) expect(screen.getByText(code)).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/login");
    });

    it("Back returns after a network failure of /setup", async () => {
        const setup = held();
        stubApi({
            "POST /api/auth/login": [{ status: 200, body: SETUP_ANSWER }],
            "POST /api/auth/mfa/setup": [setup.promise],
        });
        renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("Code from your app"), "123456{Enter}");
        expect(screen.getByRole("button", { name: "Back to sign in" })).toBeDisabled();
        setup.fail();
        await screen.findByRole("alert");
        await waitFor(() =>
            expect(screen.getByRole("button", { name: "Back to sign in" })).toBeEnabled(),
        );
    });

    it("a /verify answered after LoginPage is gone does not navigate or start a session", async () => {
        const verify = held();
        stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [verify.promise],
        });
        const { router, queryClient } = renderLogin();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "123456{Enter}");
        cleanup();
        verify.release({ status: 200, body: ME });
        await new Promise((resolve) => setTimeout(resolve, 50));
        expect(router.state.location.pathname).toBe("/login");
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
    });

    it("sample accounts cannot start or change a password sign-in that is running", async () => {
        const login = held();
        stubApi({
            "GET /api/demo": [
                { status: 200, body: { password: "demo-pw", inbox_url: "http://x.test" } },
            ],
            "POST /api/auth/login": [login.promise],
        });
        renderLogin();
        await screen.findByRole("region", { name: "Sample accounts" });
        const user = await passPasswordStep();
        expect(screen.getByRole("button", { name: "Evaluator 2" })).toBeDisabled();
        expect(screen.getByRole("button", { name: "Start the tour" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "Evaluator 2" }));
        expect(screen.getByLabelText("Email")).toHaveValue("a@b.test");
        login.release(CODE_STEP);
        await screen.findByRole("heading", { name: "Enter your code" });
    });
});

describe("LoginPage double submit under Strict Mode", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it("Enter twice on the code sends one request and ends signed in", async () => {
        const verify = held();
        const log = stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [verify.promise],
        });
        renderLoginStrict();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "123456{Enter}{Enter}");
        verify.release({ status: 200, body: ME });
        expect(await screen.findByText("Home page")).toBeInTheDocument();
        expect(count(log, "POST /api/auth/mfa/verify")).toBe(1);
    });

    it("Enter then a click on the code step sends one request", async () => {
        const verify = held();
        const log = stubApi({
            "POST /api/auth/login": [CODE_STEP],
            "POST /api/auth/mfa/verify": [verify.promise],
        });
        renderLoginStrict();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("6-digit code"), "123456{Enter}");
        await user.click(screen.getByRole("button", { name: /Sign in|Checking/ }));
        verify.release({ status: 200, body: ME });
        await screen.findByText("Home page");
        expect(count(log, "POST /api/auth/mfa/verify")).toBe(1);
    });

    it("Enter twice and Enter then a click on the setup step send one request", async () => {
        const setup = held();
        const log = stubApi({
            "POST /api/auth/login": [{ status: 200, body: SETUP_ANSWER }],
            "POST /api/auth/mfa/setup": [setup.promise],
        });
        renderLoginStrict();
        const user = await passPasswordStep();
        await user.type(await screen.findByLabelText("Code from your app"), "123456{Enter}{Enter}");
        await user.click(screen.getByRole("button", { name: /Turn on|Checking/ }));
        setup.release({ status: 200, body: { me: ME, recovery_codes: CODES } });
        await screen.findByRole("heading", { name: "Save your recovery codes" });
        expect(count(log, "POST /api/auth/mfa/setup")).toBe(1);
    });
});
