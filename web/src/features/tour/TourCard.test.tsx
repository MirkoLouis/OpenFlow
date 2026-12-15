import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { createQueryClient } from "../../lib/queryClient";
import { renderWithProviders } from "../../test/renderWithProviders";
import { newProgress, saveProgress } from "./progress";
import { TOUR_STEPS } from "./steps";
import { savedProgress, serveWorld, newWorld, IDS, DEMO_REPLY } from "./tourTestKit";
import { TourCard } from "./TourCard";

// The card on a login-like page, with a landing route to observe the navigation.
function renderCard(onPick = vi.fn()) {
    const view = renderWithProviders(
        [
            { path: "/login", element: <TourCard demo={DEMO_REPLY} onPick={onPick} /> },
            { path: "/jobs", element: <p>Jobs page</p> },
        ],
        "/login",
    );
    return { ...view, onPick };
}

beforeEach(() => {
    localStorage.clear();
});

describe("TourCard", () => {
    it("invites to the tour and names the number of steps", () => {
        serveWorld(newWorld());
        renderCard();
        expect(
            screen.getByRole("heading", { name: "New here? Take the tour" }),
        ).toBeInTheDocument();
        expect(screen.getByText(/11 steps/)).toBeInTheDocument();
    });

    it("Start the tour signs in as the recruiter, stores the ids and lands on /jobs", async () => {
        const world = serveWorld(newWorld());
        const { router } = renderCard();
        await userEvent.setup().click(screen.getByRole("button", { name: "Start the tour" }));
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/jobs");
        expect(world.user).toEqual({ login: "recruiter", org: "demo-a" });
        expect(savedProgress()).toMatchObject({ ids: IDS, current: 0 });
    });

    it.each([
        ["job", { job: {}, columns: [] }],
        [
            "Luis Garcia",
            {
                job: {},
                columns: [
                    {
                        stage_key: "applied",
                        name: "Applied",
                        milestone: "x",
                        applications: [{ id: IDS.mariaId, candidate_name: "Maria Santos" }],
                    },
                ],
            },
        ],
    ])("a board without %s shows the reset command and stays", async (_missing, board) => {
        serveWorld(newWorld({ boardOverride: { status: 200, body: board } }));
        const { router } = renderCard();
        await userEvent.setup().click(screen.getByRole("button", { name: "Start the tour" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("rm -rf .demo-data");
        expect(router.state.location.pathname).toBe("/login");
        expect(savedProgress()).toBeNull();
    });

    it("a missing DepEd Teacher I job shows the reset command and stays", async () => {
        serveWorld(newWorld({ jobsByOrg: { "demo-a": [], "demo-b": [] } }));
        renderCard();
        await userEvent.setup().click(screen.getByRole("button", { name: "Start the tour" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("rm -rf .demo-data");
    });

    it("the account buttons fill the form with the sample password", async () => {
        serveWorld(newWorld());
        const { onPick } = renderCard();
        const region = screen.getByRole("region", { name: "Sample accounts" });
        await userEvent.setup().click(within(region).getByRole("button", { name: "HR admin" }));
        expect(onPick).toHaveBeenCalledWith("hr_admin@demo-a.test", "demo-pw");
    });

    it("says Start the tour without saved progress", () => {
        serveWorld(newWorld());
        renderCard();
        expect(screen.getByRole("button", { name: "Start the tour" })).toBeInTheDocument();
    });

    it("says Continue the tour with unfinished saved progress", () => {
        serveWorld(newWorld());
        saveProgress({ ...newProgress(IDS), current: 3, done: ["board"] });
        renderCard();
        expect(screen.getByRole("button", { name: "Continue the tour" })).toBeInTheDocument();
    });

    it("says Start the tour when the saved tour is finished", () => {
        serveWorld(newWorld());
        saveProgress({ ...newProgress(IDS), current: TOUR_STEPS.length });
        renderCard();
        expect(screen.getByRole("button", { name: "Start the tour" })).toBeInTheDocument();
    });

    it("continuing keeps the step and the done list when the ids are the same", async () => {
        serveWorld(newWorld());
        saveProgress({ ...newProgress(IDS), current: 3, done: ["board", "move"], collapsed: true });
        renderCard();
        await userEvent.setup().click(screen.getByRole("button", { name: "Continue the tour" }));
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
        expect(savedProgress()).toMatchObject({ ids: IDS, current: 3, done: ["board", "move"] });
    });

    it("starts fresh when the saved ids are not the ones just found", async () => {
        serveWorld(newWorld());
        saveProgress({
            ...newProgress({ ...IDS, jobId: "stale-job" }),
            current: 3,
            done: ["board"],
        });
        renderCard();
        await userEvent.setup().click(screen.getByRole("button", { name: "Continue the tour" }));
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
        expect(savedProgress()).toMatchObject({ ids: IDS, current: 0, done: [] });
    });

    it("starts fresh when the saved tour is finished", async () => {
        serveWorld(newWorld());
        saveProgress({ ...newProgress(IDS), current: TOUR_STEPS.length, done: ["board"] });
        renderCard();
        await userEvent.setup().click(screen.getByRole("button", { name: "Start the tour" }));
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
        expect(savedProgress()).toMatchObject({ ids: IDS, current: 0, done: [] });
    });

    // Renders the card at /login with the given route state, as after a failed switch.
    function renderWithState(state: unknown) {
        const router = createMemoryRouter(
            [{ path: "/login", element: <TourCard demo={DEMO_REPLY} onPick={vi.fn()} /> }],
            { initialEntries: [{ pathname: "/login", state }] },
        );
        render(
            <QueryClientProvider client={createQueryClient()}>
                <RouterProvider router={router} />
            </QueryClientProvider>,
        );
    }

    it("shows a failure from the route state", () => {
        serveWorld(newWorld());
        renderWithState({ tourFailure: { message: "Could not sign in as X.", showReset: true } });
        expect(screen.getByRole("alert")).toHaveTextContent("Could not sign in as X.");
        expect(screen.getByRole("alert")).toHaveTextContent("rm -rf .demo-data");
    });

    it.each([
        ["nothing", undefined],
        ["a string", "oops"],
        ["a wrong shape", { tourFailure: { message: 5, showReset: "yes" } }],
        ["an unrelated object", { from: "/jobs" }],
    ])("ignores route state that is %s", (_name, state) => {
        serveWorld(newWorld());
        renderWithState(state);
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("clears a route-state failure when the visitor tries again", async () => {
        serveWorld(newWorld());
        renderWithState({ tourFailure: { message: "Could not sign in as X.", showReset: false } });
        await userEvent.setup().click(screen.getByRole("button", { name: "Start the tour" }));
        await waitFor(() =>
            expect(screen.queryByText("Could not sign in as X.")).not.toBeInTheDocument(),
        );
    });

    it("a logout that cannot reach the server says the server did not answer", async () => {
        serveWorld(newWorld({ logoutNetworkFailure: true }));
        renderCard();
        await userEvent.setup().click(screen.getByRole("button", { name: "Start the tour" }));
        const alert = await screen.findByRole("alert");
        expect(alert).toHaveTextContent(
            "Could not sign in as Recruiter. The server did not answer.",
        );
        expect(alert).not.toHaveTextContent("reset");
    });

    it("a logout answering 500 says switching did not work and claims nothing else", async () => {
        serveWorld(
            newWorld({
                logoutReply: {
                    status: 500,
                    body: { error: { code: "x", message: "x", details: null } },
                },
            }),
        );
        renderCard();
        await userEvent.setup().click(screen.getByRole("button", { name: "Start the tour" }));
        const alert = await screen.findByRole("alert");
        expect(alert).toHaveTextContent("Switching to Recruiter did not work. Try again.");
        expect(alert).not.toHaveTextContent("signed in as before");
        expect(alert).not.toHaveTextContent("reset");
    });
});
