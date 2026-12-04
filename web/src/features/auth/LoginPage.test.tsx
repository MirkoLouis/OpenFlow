import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetch } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { LoginPage } from "./LoginPage";

const meBody = {
    user: { id: "0190a000-0000-7000-8000-000000000001", email: "a@b.test", display_name: "Ada" },
    org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
    roles: ["owner"],
    permissions: { "job.view": "all" },
};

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
async function submitCredentials(email: string, password: string) {
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Email"), email);
    await user.type(screen.getByLabelText("Password"), password);
    await user.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("LoginPage", () => {
    it("LoginPage shows invalid credentials message", async () => {
        mockFetch({
            status: 401,
            body: { error: { code: "auth.invalid_credentials", message: "bad", details: null } },
        });
        renderLogin();
        await submitCredentials("a@b.test", "wrong-password");
        expect(await screen.findByRole("alert")).toHaveTextContent("Wrong email or password.");
    });

    it("LoginPage validates email format before submit", async () => {
        const spy = mockFetch({ status: 200, body: meBody });
        renderLogin();
        await submitCredentials("not-an-email", "secret");
        expect(await screen.findByText("Enter a valid email address.")).toBeInTheDocument();
        // The error is announced with its input through aria-describedby.
        expect(screen.getByLabelText("Email")).toHaveAccessibleDescription(
            "Enter a valid email address.",
        );
        expect(spy).not.toHaveBeenCalled();
    });

    it("LoginPage shows the rate limit message on 429", async () => {
        mockFetch({
            status: 429,
            body: {
                error: { code: "auth.too_many_attempts", message: "slow down", details: null },
            },
        });
        renderLogin();
        await submitCredentials("a@b.test", "secret");
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Too many attempts. Try again later.",
        );
    });

    it("LoginPage shows the rate limit message for any 429 code", async () => {
        mockFetch({
            status: 429,
            body: {
                error: { code: "http.too_many_requests", message: "slow down", details: null },
            },
        });
        renderLogin();
        await submitCredentials("a@b.test", "secret");
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Too many attempts. Try again later.",
        );
    });

    it("LoginPage navigates to / after success", async () => {
        mockFetch({ status: 200, body: meBody });
        const { router, queryClient } = renderLogin();
        await submitCredentials("a@b.test", "secret");
        expect(await screen.findByText("Home page")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/");
        expect(queryClient.getQueryData(["me"])).toMatchObject({ roles: ["owner"] });
    });

    it("LoginPage follows a safe next path", async () => {
        mockFetch({ status: 200, body: meBody });
        renderLogin("/login?next=%2Fjobs");
        await submitCredentials("a@b.test", "secret");
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
    });

    it("LoginPage ignores an open-redirect next path", async () => {
        mockFetch({ status: 200, body: meBody });
        const { router } = renderLogin("/login?next=%2F%2Fevil.com");
        await submitCredentials("a@b.test", "secret");
        await waitFor(() => expect(router.state.location.pathname).toBe("/"));
        expect(await screen.findByText("Home page")).toBeInTheDocument();
    });
});
