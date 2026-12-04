import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetchRoutes } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { MoveButtons } from "./MoveButtons";
import { applicationFixture, errorBody, meFixture } from "./fixtures";
import type { ApplicationDetail } from "./queries";

const application = applicationFixture as unknown as ApplicationDetail;
const MOVE_ROUTE = "POST /api/applications/app-1/moves";

// Renders MoveButtons for the fixture application.
function renderButtons() {
    return renderWithProviders(
        [{ path: "/", element: <MoveButtons application={application} /> }],
        "/",
    );
}

describe("MoveButtons", () => {
    it("MoveButtons shows gate reasons on 422", async () => {
        mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture() },
            [MOVE_ROUTE]: {
                status: 422,
                body: errorBody("move.gate_failed", {
                    reasons: ["Average score is below 3", "No scorecard"],
                }),
            },
        });
        renderButtons();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Interview" }));
        expect(await screen.findByText("Average score is below 3")).toBeInTheDocument();
        expect(screen.getByText("No scorecard")).toBeInTheDocument();
        // Without application.override_gate there is no override offer.
        expect(
            screen.queryByRole("button", { name: "Override with reason" }),
        ).not.toBeInTheDocument();
    });

    it("MoveButtons shows reload message on 409", async () => {
        mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture() },
            [MOVE_ROUTE]: { status: 409, body: errorBody("move.version_conflict") },
        });
        renderButtons();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Interview" }));
        expect(
            await screen.findByText("Someone else moved this applicant. Reload to see the latest."),
        ).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
    });

    it("sends expected_version and prompts for a reason when required", async () => {
        const spy = mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture() },
            [MOVE_ROUTE]: {
                status: 200,
                body: {
                    application_id: "app-1",
                    from_stage: "screening",
                    to_stage: "not_selected",
                    version: 4,
                    gate_overridden: false,
                },
            },
        });
        renderButtons();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Not selected" }));
        const confirm = screen.getByRole("button", { name: "Confirm move" });
        expect(confirm).toBeDisabled();
        await user.type(screen.getByLabelText("Reason"), "Not a fit");
        await user.click(confirm);
        await waitFor(() => expect(screen.queryByLabelText("Reason")).not.toBeInTheDocument());
        const moveCall = spy.mock.calls.find(([, init]) => init?.method === "POST");
        expect(JSON.parse(String(moveCall?.[1]?.body))).toEqual({
            to_stage: "not_selected",
            expected_version: 3,
            reason: "Not a fit",
        });
    });

    it("offers an override with reason after a failed gate", async () => {
        const spy = mockFetchRoutes({
            "GET /api/auth/me": { status: 200, body: meFixture(["application.override_gate"]) },
            [MOVE_ROUTE]: [
                { status: 422, body: errorBody("move.gate_failed", { reasons: ["No scorecard"] }) },
                {
                    status: 200,
                    body: {
                        application_id: "app-1",
                        from_stage: "screening",
                        to_stage: "interview",
                        version: 4,
                        gate_overridden: true,
                    },
                },
            ],
        });
        renderButtons();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Interview" }));
        await user.click(await screen.findByRole("button", { name: "Override with reason" }));
        await user.type(screen.getByLabelText("Reason"), "Approved by director");
        await user.click(screen.getByRole("button", { name: "Confirm move" }));
        await waitFor(() => expect(screen.queryByText("No scorecard")).not.toBeInTheDocument());
        const posts = spy.mock.calls.filter(([, init]) => init?.method === "POST");
        expect(JSON.parse(String(posts[1]?.[1]?.body))).toEqual({
            to_stage: "interview",
            expected_version: 3,
            reason: "Approved by director",
            override_gate: true,
        });
    });
});
