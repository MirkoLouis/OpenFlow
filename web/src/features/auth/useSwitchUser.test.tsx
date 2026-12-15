import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useQuery } from "@tanstack/react-query";
import { Outlet } from "react-router";
import { describe, expect, it } from "vitest";
import { mockFetchRoutes, type MockReply } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { apiClient } from "../../lib/apiClient";
import { useMe } from "./useMe";
import { useSwitchUser } from "./useSwitchUser";

function meBody(name: string) {
    return {
        user: {
            id: "0190a000-0000-7000-8000-000000000001",
            email: `${name}@b.test`,
            display_name: name,
        },
        org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
        roles: ["owner"],
        permissions: {},
    };
}

const CREDENTIALS = { email: "new@b.test", password: "pw" };

// Shell-like layout: stays mounted with its own me and jobs observers, plus a switch button.
function Shell({ prepare }: { prepare?: () => Promise<void> }) {
    const switchUser = useSwitchUser();
    const me = useMe();
    const jobs = useQuery({
        queryKey: ["jobs"],
        queryFn: () => apiClient.get<{ owner: string }>("/api/jobs"),
    });
    return (
        <div>
            <p>user: {me.data?.user.display_name ?? "none"}</p>
            <p>jobs: {jobs.data?.owner ?? "none"}</p>
            <button
                onClick={() =>
                    void switchUser(CREDENTIALS, "/target", prepare).catch(() => undefined)
                }
            >
                Switch
            </button>
            <Outlet />
        </div>
    );
}

// Renders the shell route under "/" and a bare login and target page outside it.
function renderShell(prepare?: () => Promise<void>) {
    return renderWithProviders(
        [
            { path: "/login", element: <p>Login page</p> },
            {
                path: "/",
                element: <Shell prepare={prepare} />,
                children: [{ path: "target", element: <p>Target page</p> }],
            },
        ],
        "/",
    );
}

function routes(login: MockReply): Record<string, MockReply | MockReply[]> {
    return {
        "POST /api/auth/logout": { status: 204 },
        "POST /api/auth/login": login,
        "GET /api/auth/me": [
            { status: 200, body: meBody("Old") },
            { status: 200, body: meBody("New") },
        ],
        "GET /api/jobs": [
            { status: 200, body: { owner: "old" } },
            { status: 200, body: { owner: "new" } },
        ],
    };
}

describe("useSwitchUser", () => {
    it("shows the new user and refetches data while the shell stays mounted", async () => {
        const spy = mockFetchRoutes(routes({ status: 200, body: meBody("New") }));
        const { router } = renderShell();
        expect(await screen.findByText("user: Old")).toBeInTheDocument();
        expect(await screen.findByText("jobs: old")).toBeInTheDocument();
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        expect(await screen.findByText("user: New")).toBeInTheDocument();
        expect(await screen.findByText("jobs: new")).toBeInTheDocument();
        await waitFor(() => expect(router.state.location.pathname).toBe("/target"));
        const calls = (spy.mock.calls as unknown as [string, RequestInit?][]).map(
            ([url, init]) => `${init?.method ?? "GET"} ${url}`,
        );
        expect(calls.indexOf("POST /api/auth/logout")).toBeGreaterThan(-1);
        expect(calls.indexOf("POST /api/auth/logout")).toBeLessThan(
            calls.indexOf("POST /api/auth/login"),
        );
    });

    it("drops the previous user's cache and seeds the new me", async () => {
        mockFetchRoutes(routes({ status: 200, body: meBody("New") }));
        const { queryClient, router } = renderWithProviders(
            [
                { path: "/login", element: <p>Login page</p> },
                { path: "/", element: <Switcher /> },
                { path: "/target", element: <p>Target page</p> },
            ],
            "/",
        );
        queryClient.setQueryData(["jobs"], { owner: "old" });
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        expect(await screen.findByText("Target page")).toBeInTheDocument();
        expect(queryClient.getQueryData(["jobs"])).toBeUndefined();
        expect(queryClient.getQueryData(["me"])).toMatchObject({ user: { display_name: "New" } });
        expect(router.state.location.pathname).toBe("/target");
    });

    it("rejects and stays put when login answers 401", async () => {
        mockFetchRoutes(
            routes({
                status: 401,
                body: {
                    error: { code: "auth.invalid_credentials", message: "bad", details: null },
                },
            }),
        );
        let outcome: unknown = "pending";
        const { router } = renderWithProviders(
            [
                { path: "/", element: <Switcher onResult={(r) => (outcome = r)} /> },
                { path: "/target", element: <p>Target page</p> },
            ],
            "/",
        );
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        await waitFor(() => expect(outcome).toMatchObject({ code: "auth.invalid_credentials" }));
        expect(router.state.location.pathname).toBe("/");
    });

    it("stays put when prepare rejects", async () => {
        mockFetchRoutes(routes({ status: 200, body: meBody("New") }));
        let outcome: unknown = "pending";
        const { router } = renderWithProviders(
            [
                {
                    path: "/",
                    element: (
                        <Switcher
                            prepare={() => Promise.reject(new Error("no seed"))}
                            onResult={(r) => (outcome = r)}
                        />
                    ),
                },
                { path: "/target", element: <p>Target page</p> },
            ],
            "/",
        );
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        await waitFor(() => expect(outcome).toMatchObject({ message: "no seed" }));
        expect(router.state.location.pathname).toBe("/");
    });
});

// Minimal component that exposes the switch result to the test.
function Switcher({
    prepare,
    onResult,
}: {
    prepare?: () => Promise<void>;
    onResult?: (error: unknown) => void;
}) {
    const switchUser = useSwitchUser();
    return (
        <button
            onClick={() =>
                void switchUser(CREDENTIALS, "/target", prepare).catch((e) => onResult?.(e))
            }
        >
            Switch
        </button>
    );
}
