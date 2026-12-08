import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { RequireAuth } from "../features/auth/RequireAuth";
import { mockFetch } from "../test/mockFetch";
import { renderWithProviders } from "../test/renderWithProviders";
import { AppShell, EmptyState } from "./AppShell";

const meBody = {
    user: { id: "0190a000-0000-7000-8000-000000000001", email: "a@b.test", display_name: "Ada" },
    org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
    roles: ["owner", "recruiter"],
    permissions: {},
};

// Shell route behind RequireAuth plus a login landing route.
function renderShell() {
    return renderWithProviders(
        [
            {
                path: "/",
                element: (
                    <RequireAuth>
                        <AppShell />
                    </RequireAuth>
                ),
                children: [{ index: true, element: <EmptyState /> }],
            },
            { path: "/login", element: <p>Login page</p> },
        ],
        "/",
    );
}

describe("AppShell", () => {
    it("shows org, user, roles and the empty state", async () => {
        mockFetch({ status: 200, body: meBody });
        renderShell();
        expect(await screen.findByText("Acme")).toBeInTheDocument();
        expect(screen.getByText("Ada (a@b.test)")).toBeInTheDocument();
        expect(screen.getByText("owner, recruiter")).toBeInTheDocument();
        expect(screen.getByText("Nothing here yet")).toBeInTheDocument();
    });

    it("shows the Operations nav link only with jobs.view", async () => {
        mockFetch({ status: 200, body: { ...meBody, permissions: { "jobs.view": "org" } } });
        renderShell();
        expect(await screen.findByRole("link", { name: "Operations" })).toHaveAttribute(
            "href",
            "/operations",
        );
        expect(screen.getByRole("link", { name: "Jobs" })).toHaveAttribute("href", "/jobs");
    });

    it("Operations nav link hidden without jobs.view", async () => {
        mockFetch({ status: 200, body: meBody });
        renderShell();
        await screen.findByText("Acme");
        expect(screen.getByRole("link", { name: "Jobs" })).toBeInTheDocument();
        expect(screen.queryByRole("link", { name: "Operations" })).not.toBeInTheDocument();
    });

    it("logout posts, clears the session and goes to /login", async () => {
        const spy = mockFetch({ status: 200, body: meBody }, { status: 204 });
        const { router, queryClient } = renderShell();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Logout" }));
        expect(await screen.findByText("Login page")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/login");
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
        expect((spy.mock.calls[1] as unknown[] | undefined)?.[0]).toBe("/api/auth/logout");
    });

    it("logout with an already expired session (401) behaves like success", async () => {
        mockFetch(
            { status: 200, body: meBody },
            {
                status: 401,
                body: { error: { code: "auth.not_authenticated", message: "no", details: null } },
            },
        );
        const { router, queryClient } = renderShell();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Logout" }));
        expect(await screen.findByText("Login page")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/login");
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
        expect(screen.queryByText("Logout failed. Please try again.")).not.toBeInTheDocument();
    });
});
