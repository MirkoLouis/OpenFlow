import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../../lib/apiClient";
import type { SampleLogin } from "../auth/sampleAccounts";
import { LoginPage } from "../auth/LoginPage";
import { AppShell } from "../../routes/AppShell";
import { renderWithProviders } from "../../test/renderWithProviders";
import { loadProgress, newProgress, saveProgress } from "./progress";
import { TOUR_STEPS } from "./steps";
import {
    IDS,
    deferred,
    newWorld,
    savedProgress,
    serveWorld,
    startedAt,
    type World,
} from "./tourTestKit";

// The shell with a page for every place a step can send the visitor.
function renderShell(path = "/jobs") {
    return renderWithProviders(
        [
            {
                path: "/",
                element: <AppShell />,
                children: [
                    { path: "jobs", element: <p>Jobs page</p> },
                    { path: "jobs/:jobId", element: <p>Board page</p> },
                    {
                        path: "jobs/:jobId/applications/:applicationId",
                        element: (
                            <>
                                <p>Application page</p>
                                <input aria-label="Notes" />
                            </>
                        ),
                    },
                    { path: "operations", element: <p>Operations page</p> },
                ],
            },
            { path: "/login", element: <LoginPage /> },
        ],
        path,
    );
}

// Signed-in world as a sample user.
function worldAs(
    login: SampleLogin,
    org: "demo-a" | "demo-b" = "demo-a",
    more: Partial<World> = {},
) {
    return serveWorld(newWorld({ user: { login, org }, ...more }));
}

const panel = () => screen.findByRole("region", { name: "Guided tour" });
const loginCalls = (world: World) => world.calls.filter((call) => call === "POST /api/auth/login");

beforeEach(() => {
    localStorage.clear();
    // Clears the in-memory copy of the progress so it cannot leak between tests.
    saveProgress(null);
});

afterEach(() => {
    vi.useRealTimers();
});

describe("TourPanel without the tour", () => {
    it("shows no panel when /api/demo answers 404", async () => {
        const world = worldAs("recruiter", "demo-a", { demo: false });
        renderShell();
        await screen.findByText("Jobs page");
        await waitFor(() => expect(world.calls).toContain("GET /api/demo"));
        expect(screen.queryByRole("region", { name: "Guided tour" })).not.toBeInTheDocument();
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("asks /api/demo only once however often the shell mounts", async () => {
        const world = worldAs("recruiter", "demo-a", { demo: false });
        renderShell();
        await screen.findByText("Jobs page");
        await waitFor(() => expect(world.calls).toContain("GET /api/demo"));
        cleanup();
        expect(world.calls.filter((call) => call === "GET /api/demo")).toHaveLength(1);
    });
});

describe("TourPanel start", () => {
    it("without progress shows one line with Start the tour", async () => {
        worldAs("owner");
        renderShell();
        const region = await panel();
        expect(within(region).getByRole("button", { name: "Start the tour" })).toBeInTheDocument();
        expect(within(region).queryByRole("button", { name: "Skip" })).not.toBeInTheDocument();
    });

    it("Start the tour signs in as the recruiter, saves the ids and opens /jobs", async () => {
        const world = worldAs("owner");
        const { router } = renderShell("/operations");
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Start the tour" }));
        expect(await screen.findByText("Tour · 1 of 11")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/jobs");
        expect(world.user).toEqual({ login: "recruiter", org: "demo-a" });
        expect(savedProgress()).toMatchObject({ ids: IDS, current: 0, done: [] });
    });

    it("sends the visitor to the login card with the reset command when the sample data is missing", async () => {
        worldAs("owner", "demo-a", {
            boardOverride: { status: 200, body: { job: {}, columns: [] } },
        });
        const { router } = renderShell("/operations");
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Start the tour" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("rm -rf .demo-data");
        expect(router.state.location.pathname).toBe("/login");
        expect(router.state.location.search).toBe("");
        expect(savedProgress()).toBeNull();
    });

    it("a double click starts one switch and disables the button meanwhile", async () => {
        const slow = deferred<{ status: number; body?: unknown }>();
        const world = worldAs("owner", "demo-a", { loginReply: slow.promise });
        renderShell("/operations");
        const user = userEvent.setup();
        const button = await screen.findByRole("button", { name: "Start the tour" });
        await user.click(button);
        await user.click(button);
        expect(button).toBeDisabled();
        expect(loginCalls(world)).toHaveLength(1);
        slow.resolve({
            status: 401,
            body: { error: { code: "auth.invalid_credentials", message: "x", details: null } },
        });
        expect(await screen.findByRole("alert")).toHaveTextContent("Could not sign in");
        expect(loginCalls(world)).toHaveLength(1);
    });
});

describe("TourPanel steps", () => {
    it("a started tour shows the step, the account, the instruction, the reason and the buttons", async () => {
        worldAs("recruiter");
        startedAt(1);
        renderShell();
        const region = await panel();
        expect(within(region).getByText("Tour · 2 of 11")).toBeInTheDocument();
        expect(
            within(region).getByRole("heading", { name: "Move an applicant" }),
        ).toBeInTheDocument();
        expect(within(region).getByText("You are: Recruiter")).toBeInTheDocument();
        expect(within(region).getByText(TOUR_STEPS[1]!.instruction)).toBeInTheDocument();
        expect(within(region).getByText(TOUR_STEPS[1]!.why)).toBeInTheDocument();
        for (const name of ["Take me there", "Back", "Skip"]) {
            expect(within(region).getByRole("button", { name })).toBeInTheDocument();
        }
    });

    it("Take me there opens the step's page", async () => {
        worldAs("recruiter");
        startedAt(1);
        const { router } = renderShell();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Take me there" }));
        expect(router.state.location.pathname).toBe(
            `/jobs/${IDS.jobId}/applications/${IDS.mariaId}`,
        );
    });

    it("Back and Skip move between steps and are saved", async () => {
        worldAs("recruiter");
        startedAt(1);
        renderShell();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Skip" }));
        expect(await screen.findByText("Tour · 3 of 11")).toBeInTheDocument();
        expect(savedProgress()?.current).toBe(2);
        await user.click(screen.getByRole("button", { name: "Back" }));
        expect(await screen.findByText("Tour · 2 of 11")).toBeInTheDocument();
        expect(savedProgress()?.done).toEqual([]);
    });

    it("a finished step shows its done text and Next, and stays until Next is clicked", async () => {
        worldAs("recruiter", "demo-a", { mariaStage: "initial_eval" });
        startedAt(1);
        renderShell(`/jobs/${IDS.jobId}/applications/${IDS.mariaId}`);
        await waitFor(() =>
            expect(screen.getByRole("status")).toHaveTextContent(TOUR_STEPS[1]!.doneText),
        );
        expect(savedProgress()?.done).toEqual(["move"]);
        expect(screen.getByText("Tour · 2 of 11")).toBeInTheDocument();
        await userEvent.setup().click(screen.getByRole("button", { name: "Next" }));
        expect(await screen.findByText("Tour · 3 of 11")).toBeInTheDocument();
    });

    it("email ticks when the inbox link is clicked, and the link opens a new tab safely", async () => {
        worldAs("recruiter");
        startedAt(2);
        renderShell();
        const link = await screen.findByRole("link", { name: "Open the inbox" });
        expect(link).toHaveAttribute("href", "http://localhost:8025");
        expect(link).toHaveAttribute("target", "_blank");
        expect(link).toHaveAttribute("rel", "noreferrer");
        link.addEventListener("click", (event) => event.preventDefault());
        await userEvent.setup().click(link);
        await waitFor(() =>
            expect(screen.getByRole("status")).toHaveTextContent(TOUR_STEPS[2]!.doneText),
        );
    });

    it("a refused move observed while the right user is signed in ticks the gate step", async () => {
        worldAs("hr_admin", "demo-a", {
            moveReply: {
                status: 422,
                body: { error: { code: "move.gate_failed", message: "x", details: null } },
            },
        });
        startedAt(3);
        renderShell();
        await panel();
        await act(async () => {
            await apiClient
                .post(`/api/applications/${IDS.mariaId}/moves`, {})
                .catch(() => undefined);
        });
        await waitFor(() =>
            expect(screen.getByRole("status")).toHaveTextContent(TOUR_STEPS[3]!.doneText),
        );
    });

    it("a refused move seen while another user is signed in ticks nothing", async () => {
        worldAs("recruiter", "demo-a", {
            moveReply: {
                status: 422,
                body: { error: { code: "move.gate_failed", message: "x", details: null } },
            },
        });
        startedAt(3);
        renderShell();
        await panel();
        await act(async () => {
            await apiClient
                .post(`/api/applications/${IDS.mariaId}/moves`, {})
                .catch(() => undefined);
        });
        expect(screen.getByRole("status")).toBeEmptyDOMElement();
        expect(savedProgress()?.done).toEqual([]);
    });

    it("a waiting step says Working on it and refetches every 3 seconds", async () => {
        vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
        const world = worldAs("hiring_manager", "demo-a", { luisStage: "appointment" });
        startedAt(6);
        renderShell(`/jobs/${IDS.jobId}/applications/${IDS.luisId}`);
        expect(await screen.findByText("Working on it")).toBeInTheDocument();
        const documentCalls = () =>
            world.calls.filter((call) => call === `GET /api/applications/${IDS.luisId}/documents`);
        const before = documentCalls().length;
        await act(async () => {
            await vi.advanceTimersByTimeAsync(3000);
        });
        await waitFor(() => expect(documentCalls().length).toBeGreaterThan(before));
        world.documents = [{ id: "d1" }];
        await act(async () => {
            await vi.advanceTimersByTimeAsync(3000);
        });
        // Only a preview request finishes the step; the arrived document ends the waiting.
        await waitFor(() => expect(screen.queryByText("Working on it")).not.toBeInTheDocument());
    });
});

describe("TourPanel user switching", () => {
    it("another user sees Continue as, and nothing ticks even when the facts match", async () => {
        const world = worldAs("viewer", "demo-a", { mariaStage: "initial_eval" });
        startedAt(1);
        renderShell();
        expect(
            await screen.findByRole("button", { name: "Continue as Recruiter" }),
        ).toBeInTheDocument();
        expect(screen.getByRole("status")).toBeEmptyDOMElement();
        expect(savedProgress()?.done).toEqual([]);
        // No fact is requested for a user who is not the step's account.
        expect(world.calls).not.toContain(`GET /api/applications/${IDS.mariaId}`);
    });

    it("Continue as switches the user and opens the step's page", async () => {
        const world = worldAs("recruiter");
        startedAt(4);
        const { router } = renderShell();
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Continue as Evaluator" }));
        await waitFor(() =>
            expect(router.state.location.pathname).toBe(
                `/jobs/${IDS.jobId}/applications/${IDS.mariaId}`,
            ),
        );
        expect(world.user).toEqual({ login: "evaluator", org: "demo-a" });
        expect(
            await screen.findByRole("heading", { name: "Fill in an evaluation" }),
        ).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: /Continue as/ })).not.toBeInTheDocument();
    });

    it("a user of the right login in the wrong organization still gets Continue as", async () => {
        worldAs("recruiter", "demo-a");
        startedAt(10);
        renderShell();
        expect(
            await screen.findByRole("button", { name: "Continue as Recruiter of Demo B" }),
        ).toBeInTheDocument();
    });

    it("a switch sends no second /api/demo request", async () => {
        const world = worldAs("recruiter");
        startedAt(4);
        renderShell();
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Continue as Evaluator" }));
        expect(
            await screen.findByRole("heading", { name: "Fill in an evaluation" }),
        ).toBeInTheDocument();
        expect(world.calls.filter((call) => call === "GET /api/demo")).toHaveLength(1);
    });
});

const EVALUATOR_REFUSED = {
    status: 401,
    body: { error: { code: "auth.invalid_credentials", message: "x", details: null } },
};
const RATE_LIMITED = {
    status: 429,
    body: { error: { code: "auth.too_many_attempts", message: "x", details: null } },
};

describe("TourPanel with blocked storage", () => {
    it("keeps the step across a user switch, which remounts the panel", async () => {
        worldAs("recruiter");
        vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
            throw new Error("blocked");
        });
        vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
            throw new Error("blocked");
        });
        try {
            startedAt(4);
            renderShell();
            await userEvent
                .setup()
                .click(await screen.findByRole("button", { name: "Continue as Evaluator" }));
            expect(
                await screen.findByRole("heading", { name: "Fill in an evaluation" }),
            ).toBeInTheDocument();
            expect(
                screen.queryByRole("button", { name: "Start the tour" }),
            ).not.toBeInTheDocument();
        } finally {
            vi.restoreAllMocks();
        }
    });
});

describe("TourPanel failed switch", () => {
    it.each([
        ["a 401", { loginReply: EVALUATOR_REFUSED }, "Could not sign in as Evaluator"],
        ["a 429", { loginReply: RATE_LIMITED }, "try again later"],
        ["a network failure", { loginNetworkFailure: true }, "The server did not answer"],
    ])(
        "%s sends the visitor to the login card with nobody signed in",
        async (_name, more, text) => {
            const world = worldAs("recruiter", "demo-a", more);
            startedAt(4, { done: ["board"] });
            const { router, queryClient } = renderShell();
            const meCalls = () => world.calls.filter((call) => call === "GET /api/auth/me").length;
            await screen.findByRole("button", { name: "Continue as Evaluator" });
            const before = meCalls();
            await userEvent
                .setup()
                .click(screen.getByRole("button", { name: "Continue as Evaluator" }));
            expect(await screen.findByRole("alert")).toHaveTextContent(text);
            expect(router.state.location.pathname).toBe("/login");
            expect(router.state.location.search).toBe("");
            expect(queryClient.getQueryData(["me"])).toBeUndefined();
            expect(screen.queryByText("Loading...")).not.toBeInTheDocument();
            expect(meCalls()).toBe(before);
            expect(savedProgress()).toMatchObject({ current: 4, done: ["board"] });
        },
    );

    it.each([
        ["a code step", { status: "mfa_code" }],
        ["a setup step", { status: "mfa_setup", secret: "S", qr_data_uri: "data:image/svg+xml;x" }],
        ["a new password step", { status: "new_password" }],
        ["a question about MFA", { status: "mfa_choice" }],
    ])("%s sends the visitor to the login card with the tour message", async (_name, body) => {
        const world = worldAs("recruiter", "demo-a", { loginReply: { status: 200, body } });
        startedAt(4, { done: ["board"] });
        const { router } = renderShell();
        await screen.findByRole("button", { name: "Continue as Evaluator" });
        await userEvent
            .setup()
            .click(screen.getByRole("button", { name: "Continue as Evaluator" }));
        const alert = await screen.findByRole("alert");
        expect(alert).toHaveTextContent(
            "This account needs another step to sign in, so the tour cannot sign in to it. Resetting the sample data removes that.",
        );
        expect(alert).toHaveTextContent("rm -rf .demo-data");
        expect(router.state.location.pathname).toBe("/login");
        expect(world.user).toBeNull();
        expect(savedProgress()).toMatchObject({ current: 4, done: ["board"] });
    });

    it("a failing prepare sends the visitor to the login card and keeps the progress", async () => {
        const world = worldAs("recruiter", "demo-a", {
            boardOverride: { status: 200, body: {} },
        });
        saveProgress({ ...newProgress({ ...IDS, jobId: "stale-job" }), current: 2 });
        const { router, queryClient } = renderShell();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Start again" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
        expect(router.state.location.pathname).toBe("/login");
        expect(queryClient.getQueryData(["me"])).toBeUndefined();
        expect(world.user).toBeNull();
        expect(savedProgress()).toMatchObject({ current: 2 });
    });

    it("the message goes away when the visitor tries again", async () => {
        const world = worldAs("recruiter", "demo-a", { loginReply: EVALUATOR_REFUSED });
        startedAt(4);
        renderShell();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Continue as Evaluator" }));
        expect(await screen.findByRole("alert")).toBeInTheDocument();
        // The retry waits for an answer, so the old message must already be gone.
        world.loginReply = deferred<{ status: number }>().promise;
        await user.click(screen.getByRole("button", { name: "Continue the tour" }));
        await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    });

    it("a failing logout shows the message in the panel and changes nothing else", async () => {
        const world = worldAs("recruiter", "demo-a", {
            logoutReply: {
                status: 500,
                body: { error: { code: "x", message: "x", details: null } },
            },
        });
        startedAt(4);
        const { router, queryClient } = renderShell("/jobs");
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Continue as Evaluator" }));
        const alert = await screen.findByRole("alert");
        expect(alert).toHaveTextContent("Switching to Evaluator did not work. Try again.");
        expect(alert).not.toHaveTextContent("signed in as before");
        expect(alert).not.toHaveTextContent("reset");
        expect(router.state.location.pathname).toBe("/jobs");
        expect(queryClient.getQueryData(["me"])).toMatchObject({ roles: ["recruiter"] });
        expect(world.user).toEqual({ login: "recruiter", org: "demo-a" });
        expect(screen.getByRole("button", { name: "Continue as Evaluator" })).toBeEnabled();
    });
});

describe("TourPanel failed first logout", () => {
    it("says the server did not answer when the logout cannot reach it", async () => {
        worldAs("recruiter", "demo-a", { logoutNetworkFailure: true });
        startedAt(4);
        renderShell("/jobs");
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Continue as Evaluator" }));
        const alert = await screen.findByRole("alert");
        expect(alert).toHaveTextContent(
            "Could not sign in as Evaluator. The server did not answer.",
        );
        expect(alert).not.toHaveTextContent("reset");
    });
});

describe("TourPanel focus", () => {
    it("moves focus to the step heading after Next", async () => {
        worldAs("recruiter", "demo-a", { mariaStage: "initial_eval" });
        startedAt(1);
        renderShell(`/jobs/${IDS.jobId}/applications/${IDS.mariaId}`);
        await userEvent.setup().click(await screen.findByRole("button", { name: "Next" }));
        expect(await screen.findByRole("heading", { name: "See the email" })).toHaveFocus();
    });

    it("moves focus to the heading after Skip, Back and a pick in All steps", async () => {
        worldAs("recruiter");
        startedAt(1);
        renderShell();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Skip" }));
        expect(await screen.findByRole("heading", { name: "See the email" })).toHaveFocus();
        await user.click(screen.getByRole("button", { name: "Back" }));
        expect(await screen.findByRole("heading", { name: "Move an applicant" })).toHaveFocus();
        await user.click(screen.getByRole("button", { name: "All steps" }));
        await user.click(screen.getByRole("button", { name: /Open a job board/ }));
        expect(await screen.findByRole("heading", { name: "Open a job board" })).toHaveFocus();
    });

    it("moves focus to the heading after a user switch remounts the panel", async () => {
        worldAs("recruiter");
        startedAt(4);
        renderShell();
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Continue as Evaluator" }));
        await waitFor(() =>
            expect(screen.getByRole("heading", { name: "Fill in an evaluation" })).toHaveFocus(),
        );
    });

    it("leaves focus alone when a step ticks", async () => {
        const world = worldAs("recruiter");
        startedAt(1);
        const { queryClient } = renderShell(`/jobs/${IDS.jobId}/applications/${IDS.mariaId}`);
        await panel();
        const notes = screen.getByLabelText("Notes");
        await userEvent.setup().click(notes);
        expect(notes).toHaveFocus();
        world.mariaStage = "initial_eval";
        await act(async () => {
            await queryClient.invalidateQueries({ queryKey: ["application", IDS.mariaId] });
        });
        await waitFor(() =>
            expect(screen.getByRole("status")).toHaveTextContent(TOUR_STEPS[1]!.doneText),
        );
        expect(notes).toHaveFocus();
    });

    it("does not take focus when the panel first appears", async () => {
        worldAs("recruiter");
        startedAt(1);
        renderShell();
        await panel();
        expect(document.body).toHaveFocus();
    });

    it("keeps a status region mounted while a step is shown", async () => {
        worldAs("recruiter");
        startedAt(1);
        renderShell();
        await panel();
        expect(screen.getByRole("status")).toBeEmptyDOMElement();
    });
});

describe("TourPanel layout state", () => {
    it("collapse, reopen and All steps keep their state after a remount", async () => {
        worldAs("recruiter");
        startedAt(1);
        renderShell();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Collapse" }));
        expect(screen.queryByText(TOUR_STEPS[1]!.instruction)).not.toBeInTheDocument();
        expect(screen.getByText("Tour · 2 of 11")).toBeInTheDocument();
        cleanup();
        renderShell();
        expect(await screen.findByText("Tour · 2 of 11")).toBeInTheDocument();
        expect(screen.queryByText(TOUR_STEPS[1]!.instruction)).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Reopen" }));
        expect(await screen.findByText(TOUR_STEPS[1]!.instruction)).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "All steps" }));
        await user.click(screen.getByRole("button", { name: /Meet a gate/ }));
        expect(await screen.findByText("Tour · 4 of 11")).toBeInTheDocument();
        cleanup();
        renderShell();
        expect(await screen.findByText("Tour · 4 of 11")).toBeInTheDocument();
        expect(loadProgress()).toMatchObject({ current: 3, collapsed: false });
    });

    it("All steps lists every step and marks the finished ones", async () => {
        worldAs("recruiter");
        startedAt(1, { done: ["board"] });
        renderShell();
        await userEvent.setup().click(await screen.findByRole("button", { name: "All steps" }));
        const list = screen.getByRole("list", { name: "All steps" });
        expect(within(list).getAllByRole("listitem")).toHaveLength(TOUR_STEPS.length);
        expect(
            within(list).getByRole("button", { name: /Open a job board.*done/i }),
        ).toBeInTheDocument();
    });
});

describe("TourPanel reset detection", () => {
    it("in demo-a, another DepEd Teacher I job means the sample data was reset", async () => {
        worldAs("recruiter");
        saveProgress({ ...newProgress({ ...IDS, jobId: "stale-job" }), current: 2 });
        renderShell();
        expect(await screen.findByText(/The sample data was reset/)).toBeInTheDocument();
        await userEvent.setup().click(screen.getByRole("button", { name: "Start again" }));
        expect(await screen.findByText("Tour · 1 of 11")).toBeInTheDocument();
        expect(savedProgress()).toMatchObject({ ids: IDS, current: 0 });
    });

    it("in demo-b the same situation changes nothing", async () => {
        worldAs("recruiter", "demo-b");
        startedAt(10);
        renderShell();
        await panel();
        expect(screen.queryByText(/The sample data was reset/)).not.toBeInTheDocument();
    });

    it("an account that sees no such job proves nothing", async () => {
        worldAs("evaluator2", "demo-a", { jobsByOrg: { "demo-a": [], "demo-b": [] } });
        saveProgress({ ...newProgress({ ...IDS, jobId: "stale-job" }), current: 9 });
        renderShell();
        await panel();
        expect(screen.queryByText(/The sample data was reset/)).not.toBeInTheDocument();
    });
});

describe("TourPanel closing page", () => {
    it("shows the three commands, the reset command and Explore freely", async () => {
        worldAs("recruiter");
        startedAt(TOUR_STEPS.length);
        renderShell();
        const region = await panel();
        const table = within(region).getByRole("table");
        for (const command of ["nix run .#demo", "nix run .#dev", "nix run .#prod"]) {
            expect(
                within(table).getByText(new RegExp(command.replace(".", "\\."))),
            ).toBeInTheDocument();
        }
        expect(region).toHaveTextContent("rm -rf .demo-data");
        // Dev and demo share one address, since only one of them runs at a time.
        expect(within(table).getAllByText("http://localhost:8080")).toHaveLength(2);
        expect(within(table).getByText("Set by the operator")).toBeInTheDocument();
        await userEvent
            .setup()
            .click(within(region).getByRole("button", { name: "Explore freely" }));
        expect(savedProgress()?.collapsed).toBe(true);
        expect(within(region).queryByRole("table")).not.toBeInTheDocument();
    });
});
