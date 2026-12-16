import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockFetchRoutes } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { LoginPage } from "./LoginPage";

const meBody = {
    user: { id: "0190a000-0000-7000-8000-000000000001", username: "ada", display_name: "Ada" },
    org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
    roles: ["owner"],
    permissions: { "job.view": "all" },
};

// Scripts the login endpoint; any other address (such as /api/demo) answers 404, the normal case.
function mockLogin(reply: { status: number; body?: unknown }) {
    return mockFetchRoutes({ "POST /api/auth/login": reply });
}

// Counts the requests a fetch spy saw for the login endpoint.
function loginRequests(spy: ReturnType<typeof mockLogin>) {
    return spy.mock.calls.filter(([url]) => String(url) === "/api/auth/login");
}

// Renders the login route plus a landing route so navigation can be observed.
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

// Fills the form and submits it.
async function submitCredentials(username: string, password: string) {
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Username"), username);
    await user.type(screen.getByLabelText("Password"), password);
    await user.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("LoginPage", () => {
    it("LoginPage shows invalid credentials message", async () => {
        mockLogin({
            status: 401,
            body: { error: { code: "auth.invalid_credentials", message: "bad", details: null } },
        });
        renderLogin();
        await submitCredentials("ada", "wrong-password");
        expect(await screen.findByRole("alert")).toHaveTextContent("Wrong username or password.");
    });

    it("LoginPage sends the username as typed, whatever its form", async () => {
        const spy = mockLogin({ status: 200, body: { status: "signed_in", me: meBody } });
        renderLogin();
        await submitCredentials(" a+b@x.test ", "secret");
        expect(await screen.findByText("Home page")).toBeInTheDocument();
        const [request] = loginRequests(spy);
        const body: unknown = JSON.parse(String((request?.[1] as RequestInit).body));
        expect(body).toEqual({ username: "a+b@x.test", password: "secret" });
    });

    it("LoginPage asks for the username without phone corrections, and lets saved logins fill", () => {
        mockLogin({ status: 401 });
        renderLogin();
        const field = screen.getByLabelText("Username");
        expect(field).toHaveAttribute("type", "text");
        expect(field).toHaveAttribute("autocomplete", "username");
        expect(field).toHaveAttribute("autocapitalize", "none");
        expect(field).toHaveAttribute("spellcheck", "false");
    });

    it("LoginPage asks for a missing username before submit", async () => {
        const spy = mockLogin({ status: 200, body: { status: "signed_in", me: meBody } });
        renderLogin();
        await submitCredentials("  ", "secret");
        expect(await screen.findByText("Enter your username.")).toBeInTheDocument();
        // The error is announced with its input through aria-describedby.
        expect(screen.getByLabelText("Username")).toHaveAccessibleDescription(
            "Enter your username.",
        );
        expect(loginRequests(spy)).toHaveLength(0);
    });

    it("LoginPage shows the rate limit message on 429", async () => {
        mockLogin({
            status: 429,
            body: {
                error: { code: "auth.too_many_attempts", message: "slow down", details: null },
            },
        });
        renderLogin();
        await submitCredentials("ada", "secret");
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Too many attempts. Try again later.",
        );
    });

    it("LoginPage shows the rate limit message for any 429 code", async () => {
        mockLogin({
            status: 429,
            body: {
                error: { code: "http.too_many_requests", message: "slow down", details: null },
            },
        });
        renderLogin();
        await submitCredentials("ada", "secret");
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Too many attempts. Try again later.",
        );
    });

    it("LoginPage navigates to / after success", async () => {
        mockLogin({ status: 200, body: { status: "signed_in", me: meBody } });
        const { router, queryClient } = renderLogin();
        await submitCredentials("ada", "secret");
        expect(await screen.findByText("Home page")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/");
        expect(queryClient.getQueryData(["me"])).toMatchObject({ roles: ["owner"] });
    });

    it("LoginPage drops a query cached by the previous user", async () => {
        mockLogin({ status: 200, body: { status: "signed_in", me: meBody } });
        const user = userEvent.setup();
        const { queryClient } = renderLogin();
        queryClient.setQueryData(["jobs"], [{ id: "previous-user-job" }]);
        await user.type(screen.getByLabelText("Username"), "ada");
        await user.type(screen.getByLabelText("Password"), "secret");
        await user.click(screen.getByRole("button", { name: "Sign in" }));
        expect(await screen.findByText("Home page")).toBeInTheDocument();
        expect(queryClient.getQueryData(["jobs"])).toBeUndefined();
        expect(queryClient.getQueryData(["me"])).toMatchObject({ roles: ["owner"] });
    });

    it("LoginPage follows a safe next path", async () => {
        mockLogin({ status: 200, body: { status: "signed_in", me: meBody } });
        renderLogin("/login?next=%2Fjobs");
        await submitCredentials("ada", "secret");
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
    });

    it("LoginPage ignores an open-redirect next path", async () => {
        mockLogin({ status: 200, body: { status: "signed_in", me: meBody } });
        const { router } = renderLogin("/login?next=%2F%2Fevil.com");
        await submitCredentials("ada", "secret");
        await waitFor(() => expect(router.state.location.pathname).toBe("/"));
        expect(await screen.findByText("Home page")).toBeInTheDocument();
    });
});

describe("LoginPage dev quick login", () => {
    // Each test stubs the demo password; restore the real environment afterwards.
    afterEach(() => {
        vi.unstubAllEnvs();
    });

    it("renders one button per demo user", () => {
        vi.stubEnv("VITE_DEMO_PASSWORD", "pw-test");
        renderLogin();
        const region = screen.getByRole("region", { name: "Dev quick login" });
        const labels = Array.from(region.querySelectorAll("button")).map((b) => b.textContent);
        expect(labels).toEqual([
            "Owner",
            "HR admin",
            "Recruiter",
            "Hiring manager",
            "Evaluator",
            "Viewer",
            "Evaluator 2",
        ]);
    });

    it("quick login fills email and password without submitting", async () => {
        vi.stubEnv("VITE_DEMO_PASSWORD", "pw-test");
        const spy = mockLogin({ status: 200, body: { status: "signed_in", me: meBody } });
        renderLogin();
        await userEvent.setup().click(screen.getByRole("button", { name: "HR admin" }));
        expect(screen.getByLabelText("Username")).toHaveValue("hr_admin@demo-a.test");
        expect(screen.getByLabelText("Password")).toHaveValue("pw-test");
        expect(loginRequests(spy)).toHaveLength(0);
    });

    it("quick login then sign in submits the filled credentials", async () => {
        vi.stubEnv("VITE_DEMO_PASSWORD", "pw-test");
        const spy = mockLogin({ status: 200, body: { status: "signed_in", me: meBody } });
        renderLogin();
        const user = userEvent.setup();
        await user.click(screen.getByRole("button", { name: "Owner" }));
        await user.click(screen.getByRole("button", { name: "Sign in" }));
        expect(await screen.findByText("Home page")).toBeInTheDocument();
        // mockFetch's spy is typed without parameters; the real call is fetch(url, init).
        const [, init] = (loginRequests(spy)[0] ?? []) as unknown as [RequestInfo, RequestInit?];
        expect(JSON.parse(String(init?.body))).toEqual({
            username: "owner@demo-a.test",
            password: "pw-test",
        });
    });

    it("hides quick login without a demo password", () => {
        vi.stubEnv("VITE_DEMO_PASSWORD", "");
        renderLogin();
        expect(screen.queryByRole("region", { name: "Dev quick login" })).not.toBeInTheDocument();
    });
});

describe("LoginPage tour card", () => {
    afterEach(() => {
        vi.unstubAllEnvs();
    });

    it("shows the card and the sample accounts in place of the dev quick login", async () => {
        vi.stubEnv("VITE_DEMO_PASSWORD", "pw-test");
        mockFetchRoutes({
            "GET /api/demo": {
                status: 200,
                body: { password: "demo-pw", inbox_url: "http://x.test" },
            },
        });
        renderLogin();
        expect(await screen.findByRole("button", { name: "Start the tour" })).toBeInTheDocument();
        expect(screen.getByRole("region", { name: "Sample accounts" })).toBeInTheDocument();
        expect(screen.queryByRole("region", { name: "Dev quick login" })).not.toBeInTheDocument();
    });

    it("sample account buttons fill the form with the password from /api/demo", async () => {
        mockFetchRoutes({
            "GET /api/demo": {
                status: 200,
                body: { password: "demo-pw", inbox_url: "http://x.test" },
            },
        });
        renderLogin();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Evaluator 2" }));
        expect(screen.getByLabelText("Username")).toHaveValue("evaluator2@demo-a.test");
        expect(screen.getByLabelText("Password")).toHaveValue("demo-pw");
    });

    it("shows no card and keeps the dev quick login when /api/demo answers 404", async () => {
        vi.stubEnv("VITE_DEMO_PASSWORD", "pw-test");
        const spy = mockFetchRoutes({});
        renderLogin();
        await waitFor(() => expect(spy).toHaveBeenCalledWith("/api/demo", expect.anything()));
        expect(screen.queryByRole("button", { name: "Start the tour" })).not.toBeInTheDocument();
        expect(screen.getByRole("region", { name: "Dev quick login" })).toBeInTheDocument();
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
});
