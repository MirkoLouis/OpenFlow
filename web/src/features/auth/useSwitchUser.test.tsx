import { QueryObserver, useQuery } from "@tanstack/react-query";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Outlet } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { apiClient } from "../../lib/apiClient";
import { renderWithProviders } from "../../test/renderWithProviders";
import { useMe } from "./useMe";
import { createQueryClient } from "../../lib/queryClient";
import {
    FurtherStepNeededError,
    SessionLostError,
    forgetSession,
    startSession,
    useSwitchUser,
} from "./useSwitchUser";

// A scripted answer, or a promise of one that the test settles later (a slow request).
type Reply = { status: number; body?: unknown };
type Scripted = Reply | Promise<Reply>;

// A promise the test resolves by hand, so slow replies need no real delay.
function deferred<T>() {
    let resolve!: (value: T) => void;
    const promise = new Promise<T>((done) => {
        resolve = done;
    });
    return { promise, resolve };
}

// Stubs fetch by "METHOD /path" with replies consumed in order (the last repeats); returns the call log.
function scriptFetch(routes: Record<string, Scripted[]>): string[] {
    const counters: Record<string, number> = {};
    const log: string[] = [];
    vi.stubGlobal(
        "fetch",
        vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
            const key = `${init?.method ?? "GET"} ${String(input).split("?")[0]}`;
            log.push(key);
            const replies = routes[key] ?? [{ status: 404 }];
            const index = Math.min(counters[key] ?? 0, replies.length - 1);
            counters[key] = (counters[key] ?? 0) + 1;
            const reply = await replies[index];
            const text = reply?.body === undefined ? null : JSON.stringify(reply.body);
            return new Response(reply?.status === 204 ? null : text, { status: reply?.status });
        }),
    );
    return log;
}

// A /me payload for a user with the given display name.
function meBody(name: string) {
    return {
        user: {
            id: "0190a000-0000-7000-8000-000000000001",
            username: name,
            display_name: name,
        },
        org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
        roles: ["owner"],
        permissions: {},
    };
}

// Scripted routes for a switch from Old to New; each list is first-call, then later calls.
function routes(overrides: Record<string, Scripted[]> = {}): Record<string, Scripted[]> {
    return {
        "POST /api/auth/logout": [{ status: 204 }],
        "POST /api/auth/login": [{ status: 200, body: { status: "signed_in", me: meBody("New") } }],
        "GET /api/auth/me": [
            { status: 200, body: meBody("Old") },
            { status: 200, body: meBody("New") },
        ],
        "GET /api/jobs": [
            { status: 200, body: { owner: "old" } },
            { status: 200, body: { owner: "new" } },
        ],
        ...overrides,
    };
}

const CREDENTIALS = { username: "new", password: "pw" };

// Shell-like layout: its own me and jobs observers, a switch button and an outlet.
function Shell() {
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
            <button onClick={() => void switchUser(CREDENTIALS, "/target").catch(() => undefined)}>
                Switch
            </button>
            <Outlet />
        </div>
    );
}

// Renders the shell at "/" with a child target route and a separate page outside it.
function renderShell() {
    return renderWithProviders(
        [
            {
                path: "/",
                element: <Shell />,
                children: [{ path: "target", element: <p>Target page</p> }],
            },
        ],
        "/",
    );
}

// Exposes the switch result to the test; the page itself has no query observers.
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
                void switchUser(CREDENTIALS, "/target", prepare).catch((error) => onResult?.(error))
            }
        >
            Switch
        </button>
    );
}

// Waits for the shell to show the old user's data, then clicks Switch.
async function switchFromLoadedShell() {
    expect(await screen.findByText("user: Old")).toBeInTheDocument();
    expect(await screen.findByText("jobs: old")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
}

describe("useSwitchUser", () => {
    it("keeps a shell mounted through the switch and shows the new user's data", async () => {
        const log = scriptFetch(routes());
        const { router } = renderShell();
        await switchFromLoadedShell();
        expect(await screen.findByText("user: New")).toBeInTheDocument();
        expect(await screen.findByText("jobs: new")).toBeInTheDocument();
        expect(screen.queryByText("user: Old")).not.toBeInTheDocument();
        expect(screen.queryByText("jobs: old")).not.toBeInTheDocument();
        await waitFor(() => expect(router.state.location.pathname).toBe("/target"));
        expect(await screen.findByText("Target page")).toBeInTheDocument();
        expect(log.indexOf("POST /api/auth/logout")).toBeLessThan(
            log.indexOf("POST /api/auth/login"),
        );
    });

    it("never shows the old user's data once the new user's name is on screen", async () => {
        scriptFetch(routes());
        renderShell();
        await switchFromLoadedShell();
        await screen.findByText("user: New");
        // jobs may still be loading, but never the previous user's list.
        expect(screen.queryByText("jobs: old")).not.toBeInTheDocument();
        expect(await screen.findByText("jobs: new")).toBeInTheDocument();
    });

    it("drops a slow request the old user started when it answers after the switch", async () => {
        const slowJobs = deferred<Reply>();
        scriptFetch(
            routes({
                "GET /api/jobs": [slowJobs.promise, { status: 200, body: { owner: "new" } }],
            }),
        );
        renderShell();
        expect(await screen.findByText("user: Old")).toBeInTheDocument();
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        expect(await screen.findByText("jobs: new")).toBeInTheDocument();
        await act(async () => {
            slowJobs.resolve({ status: 200, body: { owner: "old" } });
        });
        expect(screen.getByText("jobs: new")).toBeInTheDocument();
        expect(screen.queryByText("jobs: old")).not.toBeInTheDocument();
    });

    it("drops a slow /me the old user started when it answers after the switch", async () => {
        const slowMe = deferred<Reply>();
        scriptFetch(routes({ "GET /api/auth/me": [slowMe.promise] }));
        const { queryClient } = renderShell();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Switch" }));
        expect(await screen.findByText("user: New")).toBeInTheDocument();
        await act(async () => {
            slowMe.resolve({ status: 200, body: meBody("Old") });
        });
        expect(screen.getByText("user: New")).toBeInTheDocument();
        expect(queryClient.getQueryData(["me"])).toMatchObject({ user: { display_name: "New" } });
    });

    it("removes a query the old user cached without an observer", async () => {
        scriptFetch(routes());
        const { queryClient, router } = renderWithProviders(
            [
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

    it.each([
        ["mfa_code", { status: "mfa_code" }],
        ["mfa_setup", { status: "mfa_setup", secret: "S", qr_data_uri: "data:image/svg+xml;x" }],
        ["new_password", { status: "new_password" }],
        ["mfa_choice", { status: "mfa_choice" }],
    ])(
        "a %s answer rejects with a SessionLostError caused by FurtherStepNeededError",
        async (_name, body) => {
            scriptFetch(routes({ "POST /api/auth/login": [{ status: 200, body }] }));
            const outcome: { error?: unknown } = {};
            renderWithProviders(
                [
                    {
                        path: "/",
                        element: <Switcher onResult={(error) => (outcome.error = error)} />,
                    },
                ],
                "/",
            );
            await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
            await waitFor(() => expect(outcome.error).toBeInstanceOf(SessionLostError));
            expect((outcome.error as SessionLostError).cause).toBeInstanceOf(
                FurtherStepNeededError,
            );
        },
    );

    it("rejects and stays put when login answers 401", async () => {
        scriptFetch(
            routes({
                "POST /api/auth/login": [
                    {
                        status: 401,
                        body: {
                            error: {
                                code: "auth.invalid_credentials",
                                message: "bad",
                                details: null,
                            },
                        },
                    },
                ],
            }),
        );
        let outcome: unknown = "pending";
        const { router } = renderWithProviders(
            [
                { path: "/", element: <Switcher onResult={(result) => (outcome = result)} /> },
                { path: "/target", element: <p>Target page</p> },
            ],
            "/",
        );
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        await waitFor(() => expect(outcome).toBeInstanceOf(SessionLostError));
        expect((outcome as SessionLostError).cause).toMatchObject({
            code: "auth.invalid_credentials",
        });
        expect(router.state.location.pathname).toBe("/");
    });

    it("stays put when prepare rejects", async () => {
        scriptFetch(routes());
        let outcome: unknown = "pending";
        const { router } = renderWithProviders(
            [
                {
                    path: "/",
                    element: (
                        <Switcher
                            prepare={() => Promise.reject(new Error("no seed"))}
                            onResult={(result) => (outcome = result)}
                        />
                    ),
                },
                { path: "/target", element: <p>Target page</p> },
            ],
            "/",
        );
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        await waitFor(() => expect(outcome).toBeInstanceOf(SessionLostError));
        expect((outcome as SessionLostError).cause).toMatchObject({ message: "no seed" });
        expect(router.state.location.pathname).toBe("/");
    });
});

describe("useSwitchUser when prepare fails", () => {
    // Renders a switcher whose prepare rejects; returns what the caller saw and the router.
    function renderFailingPrepare(error: Error) {
        const outcome: { error: unknown } = { error: "pending" };
        const view = renderWithProviders(
            [
                {
                    path: "/",
                    element: (
                        <Switcher
                            prepare={() => Promise.reject(error)}
                            onResult={(result) => (outcome.error = result)}
                        />
                    ),
                },
                { path: "/target", element: <p>Target page</p> },
            ],
            "/",
        );
        return { ...view, outcome };
    }

    it("logs out again after the login, in the order login, prepare, logout", async () => {
        const log = scriptFetch(routes());
        const order: string[] = [];
        const failure = new Error("no seed");
        const { outcome } = renderFailingPrepare(failure);
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        await waitFor(() => expect(outcome.error).toBeInstanceOf(SessionLostError));
        expect((outcome.error as SessionLostError).cause).toBe(failure);
        order.push(...log);
        expect(order).toEqual([
            "POST /api/auth/logout",
            "POST /api/auth/login",
            "POST /api/auth/logout",
        ]);
    });

    it("carries the original error as cause even when the second logout fails", async () => {
        scriptFetch(
            routes({
                "POST /api/auth/logout": [
                    { status: 204 },
                    { status: 500, body: { error: { code: "x", message: "x", details: null } } },
                ],
            }),
        );
        const failure = new Error("no seed");
        const { outcome } = renderFailingPrepare(failure);
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        await waitFor(() => expect(outcome.error).toBeInstanceOf(SessionLostError));
        expect((outcome.error as SessionLostError).cause).toBe(failure);
    });

    it("leaves the cache and the route as they were", async () => {
        scriptFetch(routes());
        const failure = new Error("no seed");
        const { outcome, router, queryClient } = renderFailingPrepare(failure);
        queryClient.setQueryData(["jobs"], [{ id: "kept" }]);
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        await waitFor(() => expect(outcome.error).toBeInstanceOf(SessionLostError));
        expect((outcome.error as SessionLostError).cause).toBe(failure);
        expect(router.state.location.pathname).toBe("/");
        expect(queryClient.getQueryData(["jobs"])).toEqual([{ id: "kept" }]);
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
    });
});

describe("useSwitchUser when the first logout fails", () => {
    it("rejects with the logout error itself and changes nothing", async () => {
        scriptFetch(
            routes({
                "POST /api/auth/logout": [
                    { status: 500, body: { error: { code: "x", message: "x", details: null } } },
                ],
            }),
        );
        let outcome: unknown = "pending";
        const { router, queryClient } = renderWithProviders(
            [
                { path: "/", element: <Switcher onResult={(result) => (outcome = result)} /> },
                { path: "/target", element: <p>Target page</p> },
            ],
            "/",
        );
        queryClient.setQueryData(["jobs"], [{ id: "kept" }]);
        await userEvent.setup().click(screen.getByRole("button", { name: "Switch" }));
        await waitFor(() => expect(outcome).toMatchObject({ status: 500 }));
        expect(outcome).not.toBeInstanceOf(SessionLostError);
        expect(router.state.location.pathname).toBe("/");
        expect(queryClient.getQueryData(["jobs"])).toEqual([{ id: "kept" }]);
    });
});

describe("startSession", () => {
    it("does not refetch a query that survives sessions", async () => {
        const calls: string[] = [];
        const client = createQueryClient();
        const observer = new QueryObserver(client, {
            queryKey: ["about-the-app"],
            queryFn: () => {
                calls.push("fetch");
                return "app";
            },
            meta: { keepAcrossSessions: true },
        });
        const unsubscribe = observer.subscribe(() => undefined);
        await waitFor(() => expect(calls).toHaveLength(1));
        startSession(client, meBody("New") as never);
        await act(async () => {
            await new Promise((resolve) => setTimeout(resolve, 20));
        });
        expect(calls).toHaveLength(1);
        unsubscribe();
    });
});

describe("forgetSession", () => {
    it("keeps a query marked keepAcrossSessions and forgets the others", async () => {
        const client = createQueryClient();
        await client.prefetchQuery({
            queryKey: ["about-the-app"],
            queryFn: () => "kept",
            meta: { keepAcrossSessions: true },
        });
        await client.prefetchQuery({ queryKey: ["about-the-user"], queryFn: () => "gone" });
        forgetSession(client);
        expect(client.getQueryData(["about-the-app"])).toBe("kept");
        expect(client.getQueryData(["about-the-user"])).toBeUndefined();
    });
});
