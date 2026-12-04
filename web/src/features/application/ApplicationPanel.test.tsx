import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetchRoutes } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { ApplicationPanel } from "./ApplicationPanel";
import { applicationFixture, errorBody, meFixture } from "./fixtures";

const routes = [
    { path: "/jobs/:jobId/applications/:applicationId", element: <ApplicationPanel /> },
];
const PATH = "/jobs/job-1/applications/app-1";

const ownSubmission = {
    id: "s-1",
    stage_key: "screening",
    form_key: "screen",
    evaluator: { id: "u-1", display_name: "Rita Recruiter" },
    data: { score: 2, notes: "Own notes" },
    submitted_at: "2026-11-04T10:00:00Z",
    updated_at: "2026-11-04T10:00:00Z",
};
const otherSubmission = {
    ...ownSubmission,
    id: "s-2",
    evaluator: { id: "u-2", display_name: "Eli Evaluator" },
    data: { score: 5, notes: "Other notes" },
};

describe("ApplicationPanel", () => {
    it("shows candidate, history and prefills the own submission, others read-only", async () => {
        mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture(["evaluation.submit"]) },
            "GET /api/applications/app-1": { status: 200, body: applicationFixture },
            "GET /api/applications/app-1/submissions": {
                status: 200,
                body: [ownSubmission, otherSubmission],
            },
        });
        renderWithProviders(routes, PATH);
        expect(await screen.findByRole("heading", { name: "Grace Hopper" })).toBeInTheDocument();
        expect(screen.getByText("grace@example.test")).toBeInTheDocument();
        // History lists both transitions, the override and its reason.
        const history = screen.getByRole("list", { name: "Stage history" });
        expect(within(history).getAllByRole("listitem")).toHaveLength(2);
        expect(history).toHaveTextContent("Gate overridden");
        expect(history).toHaveTextContent("Looks promising");
        // Stage names, not raw keys, are shown.
        expect(history).toHaveTextContent("Applied → Screening");
        expect(screen.getByText("Stage: Screening")).toBeInTheDocument();
        // The own submission is the editable form, prefilled.
        await waitFor(() => expect(screen.getAllByLabelText("Notes")[0]).toHaveValue("Own notes"));
        // The other evaluator's submission is read-only.
        const other = screen.getByRole("region", { name: "Submission by Eli Evaluator" });
        expect(within(other).getByLabelText("Notes")).toBeDisabled();
        expect(within(other).getByLabelText("Notes")).toHaveValue("Other notes");
    });

    it("saves the own submission and maps submission.invalid field errors", async () => {
        const spy = mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture(["evaluation.submit"]) },
            "GET /api/applications/app-1": { status: 200, body: applicationFixture },
            "GET /api/applications/app-1/submissions": { status: 200, body: [] },
            "POST /api/applications/app-1/submissions": {
                status: 422,
                body: errorBody("submission.invalid", {
                    fields: [{ path: "notes", message: "is too long" }],
                }),
            },
        });
        renderWithProviders(routes, PATH);
        const user = userEvent.setup();
        await user.click(await screen.findByRole("radio", { name: "3" }));
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(await screen.findByText("is too long")).toBeInTheDocument();
        const post = spy.mock.calls.find(([, init]) => init?.method === "POST");
        expect(JSON.parse(String(post?.[1]?.body))).toEqual({
            stage_key: "screening",
            data: { score: 3 },
        });
    });

    it("refetches the application after a save so gate hints are fresh", async () => {
        const spy = mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture(["evaluation.submit"]) },
            "GET /api/applications/app-1": { status: 200, body: applicationFixture },
            "GET /api/applications/app-1/submissions": { status: 200, body: [] },
            "POST /api/applications/app-1/submissions": { status: 201, body: ownSubmission },
        });
        renderWithProviders(routes, PATH);
        const user = userEvent.setup();
        await user.click(await screen.findByRole("radio", { name: "3" }));
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() => {
            const detailCalls = spy.mock.calls.filter(
                ([url, init]) =>
                    String(url) === "/api/applications/app-1" && (init?.method ?? "GET") === "GET",
            );
            expect(detailCalls).toHaveLength(2);
        });
    });

    it("clears the Saved status when the stage changes", async () => {
        mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture(["evaluation.submit"]) },
            "GET /api/applications/app-1": [
                { status: 200, body: applicationFixture },
                {
                    status: 200,
                    body: {
                        ...applicationFixture,
                        current_stage_key: "interview",
                        current_stage_name: "Interview",
                    },
                },
            ],
            "GET /api/applications/app-1/submissions": { status: 200, body: [] },
            "POST /api/applications/app-1/submissions": { status: 201, body: ownSubmission },
        });
        renderWithProviders(routes, PATH);
        const user = userEvent.setup();
        await user.click(await screen.findByRole("radio", { name: "3" }));
        await user.click(screen.getByRole("button", { name: "Save" }));
        // The refetch after the save reports a new stage: its form starts without "Saved.".
        expect(await screen.findByText("Stage: Interview")).toBeInTheDocument();
        expect(screen.queryByText("Saved.")).not.toBeInTheDocument();
    });

    it("shows a retryable error, not an empty form, when submissions fail to load", async () => {
        mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture(["evaluation.submit"]) },
            "GET /api/applications/app-1": { status: 200, body: applicationFixture },
            "GET /api/applications/app-1/submissions": { status: 500, body: {} },
        });
        renderWithProviders(routes, PATH);
        expect(await screen.findByText("Could not load your evaluation.")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    });

    it("shows an empty form when submissions are forbidden (no view_own)", async () => {
        mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture(["evaluation.submit"]) },
            "GET /api/applications/app-1": { status: 200, body: applicationFixture },
            "GET /api/applications/app-1/submissions": {
                status: 403,
                body: errorBody("authz.missing_permission"),
            },
        });
        renderWithProviders(routes, PATH);
        expect(await screen.findByRole("button", { name: "Save" })).toBeInTheDocument();
        expect(screen.queryByText("Could not load your evaluation.")).not.toBeInTheDocument();
    });

    it("renders the error state", async () => {
        mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture() },
            "GET /api/applications/app-1": { status: 404, body: errorBody("resource.not_found") },
        });
        renderWithProviders(routes, PATH);
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Could not load the application.",
        );
    });
});
