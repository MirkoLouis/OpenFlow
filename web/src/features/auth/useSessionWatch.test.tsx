import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../../lib/apiClient";
import { renderWithProviders } from "../../test/renderWithProviders";
import { count, errorReply, stubApi, type Reply } from "../../test/stubApi";
import { RequireAuth } from "./RequireAuth";
import { useSwitchUser } from "./useSwitchUser";

const ME = "GET /api/auth/me";
const JOBS = "GET /api/jobs";
const ENDED = errorReply(401, "auth.not_authenticated");

// A signed-in answer of /me for the given name.
const signedIn = (name: string): Reply => ({
    status: 200,
    body: {
        user: { id: `u-${name}`, username: name, display_name: name },
        org: { id: "o-1", name: "Acme", slug: "acme" },
        roles: [],
        permissions: {},
    },
});

// A page with a request that ignores its failure and a button that switches the user.
function Page() {
    const switchUser = useSwitchUser();
    return (
        <>
            <p>Secret content</p>
            <button onClick={() => void apiClient.get("/api/jobs").catch(() => undefined)}>
                Load jobs
            </button>
            <button onClick={() => void switchUser({ username: "eve", password: "pw" }, "/secret")}>
                Switch
            </button>
        </>
    );
}

// Opens the protected page and waits until it is shown.
async function openPage(routes: Record<string, (Reply | Promise<Reply>)[]>) {
    const log = stubApi(routes);
    const page = (
        <RequireAuth>
            <Page />
        </RequireAuth>
    );
    renderWithProviders(
        [
            { path: "/secret", element: page },
            { path: "/login", element: <p>Login page</p> },
        ],
        "/secret",
    );
    await screen.findByText("Secret content");
    return log;
}

describe("useSessionWatch", () => {
    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
    });

    it("leads to sign-in as soon as any request finds the session ended", async () => {
        await openPage({ [ME]: [signedIn("ada"), ENDED], [JOBS]: [ENDED] });
        await userEvent.setup().click(screen.getByRole("button", { name: "Load jobs" }));
        expect(await screen.findByText("Login page")).toBeInTheDocument();
        expect(screen.queryByText("Secret content")).not.toBeInTheDocument();
    });

    it("leads to sign-in within five seconds when nothing is clicked", async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        await openPage({ [ME]: [signedIn("ada"), ENDED] });
        await act(() => vi.advanceTimersByTimeAsync(5000));
        expect(await screen.findByText("Login page")).toBeInTheDocument();
    });

    it("checks at once when the window gets the focus", async () => {
        await openPage({ [ME]: [signedIn("ada"), ENDED] });
        act(() => void window.dispatchEvent(new Event("focus")));
        expect(await screen.findByText("Login page")).toBeInTheDocument();
    });

    it("sends nothing while the tab is hidden", async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        const log = await openPage({ [ME]: [signedIn("ada")] });
        vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
        await act(() => vi.advanceTimersByTimeAsync(20_000));
        expect(count(log, ME)).toBe(1);
    });

    it("keeps the page when the cookie already has a new token", async () => {
        const log = await openPage({ [ME]: [signedIn("ada")], [JOBS]: [ENDED] });
        await userEvent.setup().click(screen.getByRole("button", { name: "Load jobs" }));
        await waitFor(() => expect(count(log, ME)).toBe(2));
        expect(screen.getByText("Secret content")).toBeInTheDocument();
    });

    it("asks once more before it believes a background check", async () => {
        const log = await openPage({ [ME]: [signedIn("ada"), ENDED, signedIn("ada")] });
        act(() => void window.dispatchEvent(new Event("focus")));
        await waitFor(() => expect(count(log, ME)).toBe(3));
        expect(screen.getByText("Secret content")).toBeInTheDocument();
        expect(screen.queryByText("Login page")).not.toBeInTheDocument();
    });

    it("keeps the page while the user is being switched", async () => {
        let answerLogin!: (reply: Reply) => void;
        const login = new Promise<Reply>((resolve) => {
            answerLogin = resolve;
        });
        const log = await openPage({
            [ME]: [signedIn("ada"), ENDED],
            [JOBS]: [ENDED],
            "POST /api/auth/logout": [{ status: 204 }],
            "POST /api/auth/login": [login],
        });
        const user = userEvent.setup();
        await user.click(screen.getByRole("button", { name: "Switch" }));
        await waitFor(() => expect(count(log, "POST /api/auth/login")).toBe(1));
        await user.click(screen.getByRole("button", { name: "Load jobs" }));
        await waitFor(() => expect(count(log, JOBS)).toBe(1));
        // The refused request has been handled once its answer and a further tick have passed.
        await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
        expect(count(log, ME)).toBe(1);
        expect(screen.getByText("Secret content")).toBeInTheDocument();
        const { body: me } = signedIn("eve");
        await act(async () => answerLogin({ status: 200, body: { status: "signed_in", me } }));
        expect(await screen.findByText("Secret content")).toBeInTheDocument();
        expect(screen.queryByText("Login page")).not.toBeInTheDocument();
    });
});
