import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../../lib/apiClient";
import type { SampleLogin } from "../auth/sampleAccounts";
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
                        element: <p>Application page</p>,
                    },
                    { path: "operations", element: <p>Operations page</p> },
                ],
            },
            { path: "/login", element: <p>Login page</p> },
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

    it("shows the reset command and stays when the sample data is missing", async () => {
        worldAs("owner", "demo-a", {
            boardOverride: { status: 200, body: { job: {}, columns: [] } },
        });
        const { router } = renderShell("/operations");
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Start the tour" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("rm -rf .demo-data");
        expect(router.state.location.pathname).toBe("/operations");
        expect(savedProgress()).toBeNull();
    });

    it("shows a message when prepare fails with an error that is not an ApiError", async () => {
        worldAs("owner", "demo-a", { boardOverride: { status: 200, body: {} } });
        renderShell("/operations");
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Start the tour" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
        expect(screen.getByRole("button", { name: "Start the tour" })).toBeEnabled();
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
        world.loginReply = null;
        slow.resolve({
            status: 401,
            body: { error: { code: "auth.invalid_credentials", message: "x", details: null } },
        });
        expect(await screen.findByRole("alert")).toBeInTheDocument();
        expect(button).toBeEnabled();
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
        const done = await screen.findByRole("status");
        expect(done).toHaveTextContent(TOUR_STEPS[1]!.doneText);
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
        expect(await screen.findByRole("status")).toHaveTextContent(TOUR_STEPS[2]!.doneText);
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
        expect(await screen.findByRole("status")).toHaveTextContent(TOUR_STEPS[3]!.doneText);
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
        expect(screen.queryByRole("status")).not.toBeInTheDocument();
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
        expect(screen.queryByRole("status")).not.toBeInTheDocument();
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

    it("a failed switch says so, names the reset command and can be tried again", async () => {
        const world = worldAs("recruiter", "demo-a", {
            loginReply: {
                status: 401,
                body: { error: { code: "auth.invalid_credentials", message: "x", details: null } },
            },
        });
        startedAt(4);
        renderShell();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Continue as Evaluator" }));
        const alert = await screen.findByRole("alert");
        expect(alert).toHaveTextContent("Could not sign in as Evaluator");
        expect(alert).toHaveTextContent("rm -rf .demo-data");
        const retry = screen.getByRole("button", { name: "Continue as Evaluator" });
        expect(retry).toBeEnabled();
        world.loginReply = null;
        await user.click(retry);
        await waitFor(() => expect(world.user).toEqual({ login: "evaluator", org: "demo-a" }));
        await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    });

    it("a 429 asks to try again later and does not blame the sample data", async () => {
        worldAs("recruiter", "demo-a", {
            loginReply: {
                status: 429,
                body: { error: { code: "auth.too_many_attempts", message: "x", details: null } },
            },
        });
        startedAt(4);
        renderShell();
        await userEvent
            .setup()
            .click(await screen.findByRole("button", { name: "Continue as Evaluator" }));
        const alert = await screen.findByRole("alert");
        expect(alert).toHaveTextContent("Could not sign in as Evaluator");
        expect(alert).toHaveTextContent("try again later");
        expect(alert).not.toHaveTextContent("rm -rf");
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
        for (const address of [
            "http://localhost:8080",
            "http://localhost:5173",
            "Set by the operator",
        ]) {
            expect(within(table).getByText(address)).toBeInTheDocument();
        }
        await userEvent
            .setup()
            .click(within(region).getByRole("button", { name: "Explore freely" }));
        expect(savedProgress()?.collapsed).toBe(true);
        expect(within(region).queryByRole("table")).not.toBeInTheDocument();
    });
});
