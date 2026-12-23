import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { RequireAuth } from "../features/auth/RequireAuth";
import { mockFetchRoutes, type MockReply } from "../test/mockFetch";
import { renderWithProviders } from "../test/renderWithProviders";
import { AppShell, EmptyState } from "./AppShell";

const meBody = {
    user: { id: "0190a000-0000-7000-8000-000000000001", username: "ada", display_name: "Ada" },
    org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
    roles: ["owner", "recruiter"],
    permissions: {},
};

const noNotifications = { status: 200, body: { items: [], unread_count: 0 } };

// Scripts the shell's requests by route: the session, the bell's list and the logout reply.
function mockShell(me: unknown = meBody, logoutReply: MockReply = { status: 204 }) {
    return mockFetchRoutes({
        "GET /api/auth/me": { status: 200, body: me },
        "GET /api/notifications": noNotifications,
        "POST /api/auth/logout": logoutReply,
    });
}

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

// Counts the GET /api/auth/me calls a fetch spy has seen.
function meRequests(spy: ReturnType<typeof mockShell>): number {
    return spy.mock.calls.filter(([url]) => String(url) === "/api/auth/me").length;
}

describe("AppShell", () => {
    it("shows org, user, roles and the empty state", async () => {
        mockShell();
        renderShell();
        expect(await screen.findByText("Acme")).toBeInTheDocument();
        expect(screen.getByText("Ada (ada)")).toBeInTheDocument();
        expect(screen.getByText("owner, recruiter")).toBeInTheDocument();
        expect(screen.getByText("Nothing here yet")).toBeInTheDocument();
    });

    it("shows the Operations nav link only with jobs.view", async () => {
        mockShell({ ...meBody, permissions: { "jobs.view": "org" } });
        renderShell();
        expect(await screen.findByRole("link", { name: "Operations" })).toHaveAttribute(
            "href",
            "/operations",
        );
        expect(screen.getByRole("link", { name: "Jobs" })).toHaveAttribute("href", "/jobs");
    });

    it("shows the notification bell", async () => {
        mockShell();
        renderShell();
        expect(await screen.findByRole("button", { name: "Notifications" })).toBeInTheDocument();
    });

    it("Operations nav link hidden without jobs.view", async () => {
        mockShell();
        renderShell();
        await screen.findByText("Acme");
        expect(screen.getByRole("link", { name: "Jobs" })).toBeInTheDocument();
        expect(screen.queryByRole("link", { name: "Operations" })).not.toBeInTheDocument();
    });

    it("shows the Users nav link with user.view", async () => {
        mockShell({ ...meBody, permissions: { "user.view": "all" } });
        renderShell();
        expect(await screen.findByRole("link", { name: "Users" })).toHaveAttribute(
            "href",
            "/users",
        );
    });

    it("hides the Users nav link without user.view", async () => {
        mockShell({ ...meBody, permissions: { "user.invite": "all" } });
        renderShell();
        await screen.findByText("Acme");
        expect(screen.queryByRole("link", { name: "Users" })).not.toBeInTheDocument();
    });

    it("shows no tour panel when /api/demo answers 404", async () => {
        const spy = mockShell();
        renderShell();
        await screen.findByText("Acme");
        await waitFor(() => expect(spy).toHaveBeenCalledWith("/api/demo", expect.anything()));
        expect(screen.queryByRole("region", { name: "Guided tour" })).not.toBeInTheDocument();
    });

    it("shows the tour panel before the page content when /api/demo answers", async () => {
        mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meBody },
            "GET /api/notifications": noNotifications,
            "GET /api/demo": { status: 200, body: { password: "pw", inbox_url: "http://x.test" } },
        });
        renderShell();
        const region = await screen.findByRole("region", { name: "Guided tour" });
        const main = screen.getByRole("main");
        // The panel comes first in document order, so it sits left of (or above) the content.
        expect(
            region.compareDocumentPosition(main) & Node.DOCUMENT_POSITION_FOLLOWING,
        ).toBeTruthy();
        expect(region.contains(main)).toBe(false);
    });

    it("logout posts, clears the session and goes to /login", async () => {
        const spy = mockShell();
        const { router, queryClient } = renderShell();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Logout" }));
        expect(await screen.findByText("Login page")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/login");
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
        expect(spy).toHaveBeenCalledWith(
            "/api/auth/logout",
            expect.objectContaining({ method: "POST" }),
        );
    });

    it("logout with an already expired session (401) behaves like success", async () => {
        mockShell(meBody, {
            status: 401,
            body: { error: { code: "auth.not_authenticated", message: "no", details: null } },
        });
        const { router, queryClient } = renderShell();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Logout" }));
        expect(await screen.findByText("Login page")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/login");
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
        expect(screen.queryByText("Logout failed. Please try again.")).not.toBeInTheDocument();
    });

    it("logout leaves /me forgotten even when the shell outlives the navigation", async () => {
        const spy = mockShell();
        // The login route is a child of the shell, so the shell stays mounted after logout.
        const { router, queryClient } = renderWithProviders(
            [
                {
                    path: "/",
                    element: <AppShell />,
                    children: [
                        { index: true, element: <EmptyState /> },
                        { path: "login", element: <p>Login page</p> },
                    ],
                },
            ],
            "/",
        );
        await userEvent.setup().click(await screen.findByRole("button", { name: "Logout" }));
        // The shell renders nothing without a session, so watch the router, not the page.
        await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
        // Let any refetch the mounted shell would start finish.
        await act(async () => {
            await new Promise((resolve) => setTimeout(resolve, 20));
        });
        expect(router.state.location.pathname).toBe("/login");
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
        expect(meRequests(spy)).toBe(1);
    });

    it("logout requests /me no more and lands on a plain /login", async () => {
        const spy = mockShell();
        const { router } = renderShell();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Logout" }));
        expect(await screen.findByText("Login page")).toBeInTheDocument();
        expect(router.state.location.pathname + router.state.location.search).toBe("/login");
        expect(meRequests(spy)).toBe(1);
    });
});
