import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { mockFetchRoutes } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { jobFixture } from "../application/fixtures";
import { JobsPage } from "./JobsPage";

const routes = [{ path: "/jobs", element: <JobsPage /> }];

describe("JobsPage", () => {
    it("lists jobs linking to their boards", async () => {
        mockFetchRoutes({ "GET /api/jobs": { status: 200, body: [jobFixture] } });
        renderWithProviders(routes, "/jobs");
        const link = await screen.findByRole("link", { name: /Software Engineer/ });
        expect(link).toHaveAttribute("href", "/jobs/job-1");
    });

    it("renders the empty state", async () => {
        mockFetchRoutes({ "GET /api/jobs": { status: 200, body: [] } });
        renderWithProviders(routes, "/jobs");
        expect(await screen.findByText("No jobs yet.")).toBeInTheDocument();
    });

    it("renders the error state with retry", async () => {
        mockFetchRoutes({ "GET /api/jobs": { status: 500, body: {} } });
        renderWithProviders(routes, "/jobs");
        expect(await screen.findByRole("alert")).toHaveTextContent("Could not load jobs.");
    });
});
