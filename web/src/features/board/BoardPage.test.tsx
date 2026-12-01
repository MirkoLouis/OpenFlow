import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { mockFetchRoutes } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { jobFixture } from "../application/fixtures";
import { BoardPage } from "./BoardPage";

const routes = [{ path: "/jobs/:jobId", element: <BoardPage /> }];

describe("BoardPage", () => {
    it("board renders loading, error and empty states", async () => {
        // Loading: the request never settles during the first assertion.
        mockFetchRoutes({ "GET /api/jobs/job-1/board": { status: 500, body: {} } });
        renderWithProviders(routes, "/jobs/job-1");
        expect(screen.getByRole("status")).toHaveTextContent("Loading");
        // Error: a failed request offers Retry.
        expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the board.");
        expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    });

    it("board renders the empty state when the pipeline has no columns", async () => {
        mockFetchRoutes({
            "GET /api/jobs/job-1/board": { status: 200, body: { job: jobFixture, columns: [] } },
        });
        renderWithProviders(routes, "/jobs/job-1");
        expect(await screen.findByText("This pipeline has no stages.")).toBeInTheDocument();
    });

    it("renders columns with cards linking to the application", async () => {
        mockFetchRoutes({
            "GET /api/jobs/job-1/board": {
                status: 200,
                body: {
                    job: jobFixture,
                    columns: [
                        {
                            stage_key: "applied",
                            name: "Applied",
                            milestone: "applied",
                            applications: [
                                {
                                    id: "app-1",
                                    candidate_name: "Grace Hopper",
                                    days_in_stage: 2,
                                    version: 1,
                                },
                            ],
                        },
                        {
                            stage_key: "screening",
                            name: "Screening",
                            milestone: "screening",
                            applications: [],
                        },
                    ],
                },
            },
        });
        renderWithProviders(routes, "/jobs/job-1");
        expect(
            await screen.findByRole("heading", { name: "Software Engineer" }),
        ).toBeInTheDocument();
        const card = screen.getByRole("link", { name: /Grace Hopper/ });
        expect(card).toHaveAttribute("href", "/jobs/job-1/applications/app-1");
        expect(card).toHaveTextContent("2 days in stage");
        expect(screen.getByText("No applicants")).toBeInTheDocument();
    });
});
