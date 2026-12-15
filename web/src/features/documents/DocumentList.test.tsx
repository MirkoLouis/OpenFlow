import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApplicationPanel } from "../application/ApplicationPanel";
import { applicationFixture, errorBody, meFixture } from "../application/fixtures";
import { mockFetchRoutes } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";

// The preview dialog lazy-loads pdf.js; it is mocked so the dialog can open without a worker.
vi.mock("pdfjs-dist", () => ({
    getDocument: () => ({ promise: new Promise(() => undefined), destroy: async () => undefined }),
    GlobalWorkerOptions: {},
}));
vi.mock("pdfjs-dist/build/pdf.worker.min.mjs?url", () => ({ default: "/worker.mjs" }));

const routes = [
    { path: "/jobs/:jobId/applications/:applicationId", element: <ApplicationPanel /> },
];
const PATH = "/jobs/job-1/applications/app-1";

const documentFixture = {
    id: "d-1",
    application_id: "app-1",
    template_key: "appointment_paper",
    media_type: "application/pdf",
    size: 20480,
    created_at: "2026-11-05T10:00:00Z",
    download_url: "/api/documents/d-1/download",
    preview_url: "/api/documents/d-1/download",
};

// Routes shared by the tests; the documents reply varies.
function panelRoutes(permissions: string[], documents: unknown) {
    return {
        "GET /api/auth/me": { status: 200, body: meFixture(permissions) },
        "GET /api/applications/app-1": { status: 200, body: applicationFixture },
        "GET /api/applications/app-1/submissions": { status: 200, body: [] },
        "GET /api/applications/app-1/documents": { status: 200, body: documents },
    };
}

describe("DocumentList", () => {
    it("renders documents with preview and download", async () => {
        mockFetchRoutes(panelRoutes(["document.view"], [documentFixture]));
        renderWithProviders(routes, PATH);
        const section = await screen.findByRole("region", { name: "Documents" });
        expect(await within(section).findByText("Appointment paper")).toBeInTheDocument();
        expect(section).toHaveTextContent("20 KB");
        const download = within(section).getByRole("link", { name: "Download" });
        expect(download).toHaveAttribute("href", "/api/documents/d-1/download");
        expect(download).toHaveAttribute("download");
        // Preview opens the dialog.
        const user = userEvent.setup();
        await user.click(within(section).getByRole("button", { name: "Preview" }));
        expect(
            await screen.findByRole("dialog", { name: "Appointment paper" }),
        ).toBeInTheDocument();
        expect(await screen.findByText("Loading preview…")).toBeInTheDocument();
    });

    it("shows the error when the preview cannot load", async () => {
        mockFetchRoutes({
            ...panelRoutes(["document.view"], [documentFixture]),
            "GET /api/documents/d-1/download": {
                status: 401,
                body: { error: { code: "auth.not_authenticated", message: "Please sign in." } },
            },
        });
        renderWithProviders(routes, PATH);
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Preview" }));
        const dialog = await screen.findByRole("dialog", { name: "Appointment paper" });
        expect(await within(dialog).findByRole("alert")).toHaveTextContent("Please sign in.");
        // The error does not trap the user: the close button still closes the dialog.
        await user.click(within(dialog).getByRole("button", { name: "Close" }));
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("hides the Preview button when there is no preview url", async () => {
        const docx = { ...documentFixture, preview_url: null, media_type: "application/x" };
        mockFetchRoutes(panelRoutes(["document.view"], [docx]));
        renderWithProviders(routes, PATH);
        const section = await screen.findByRole("region", { name: "Documents" });
        expect(await within(section).findByRole("link", { name: "Download" })).toBeInTheDocument();
        expect(within(section).queryByRole("button", { name: "Preview" })).not.toBeInTheDocument();
    });

    it("hides the documents section without document.view", async () => {
        const spy = mockFetchRoutes(panelRoutes([], []));
        renderWithProviders(routes, PATH);
        expect(await screen.findByRole("heading", { name: "Grace Hopper" })).toBeInTheDocument();
        expect(screen.queryByRole("region", { name: "Documents" })).not.toBeInTheDocument();
        const urls = spy.mock.calls.map(([url]) => String(url));
        expect(urls).not.toContain("/api/applications/app-1/documents");
    });

    it("shows the empty state", async () => {
        mockFetchRoutes(panelRoutes(["document.view"], []));
        renderWithProviders(routes, PATH);
        expect(await screen.findByText("No documents yet.")).toBeInTheDocument();
    });

    it("shows an error when the list cannot load", async () => {
        mockFetchRoutes({
            ...panelRoutes(["document.view"], []),
            "GET /api/applications/app-1/documents": {
                status: 500,
                body: errorBody("internal"),
            },
        });
        renderWithProviders(routes, PATH);
        expect(await screen.findByText("Could not load the documents.")).toBeInTheDocument();
    });
});
