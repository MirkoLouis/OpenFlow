import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../lib/apiClient";

const mocks = vi.hoisted(() => ({
    getDocument: vi.fn(),
    getBytes: vi.fn(),
}));

vi.mock("pdfjs-dist", () => ({
    getDocument: mocks.getDocument,
    GlobalWorkerOptions: {},
}));
vi.mock("pdfjs-dist/build/pdf.worker.min.mjs?url", () => ({ default: "/worker.mjs" }));
vi.mock("../../lib/apiClient", async (importOriginal) => {
    const original = await importOriginal<typeof import("../../lib/apiClient")>();
    return { ...original, apiClient: { ...original.apiClient, getBytes: mocks.getBytes } };
});

import PdfPreview from "./PdfPreview";

// A fake pdf.js page whose render resolves immediately.
function fakePage() {
    return {
        getViewport: ({ scale }: { scale: number }) => ({
            width: 100 * scale,
            height: 140 * scale,
        }),
        render: () => ({ promise: Promise.resolve() }),
    };
}

// Makes getDocument return a loading task for a document with the given page count.
function mockDocument(pageCount: number) {
    const taskDestroy = vi.fn(async () => undefined);
    const pdf = { numPages: pageCount, getPage: async () => fakePage() };
    mocks.getDocument.mockReturnValue({ promise: Promise.resolve(pdf), destroy: taskDestroy });
    return { taskDestroy };
}

describe("PdfPreview", () => {
    beforeEach(() => {
        vi.resetAllMocks();
        // jsdom has no canvas implementation.
        HTMLCanvasElement.prototype.getContext = vi.fn(() => ({})) as never;
    });

    it("preview renders one canvas per page from the fetched bytes", async () => {
        const bytes = new Uint8Array([1, 2, 3]);
        mocks.getBytes.mockResolvedValue(bytes);
        mockDocument(3);
        const { container } = render(<PdfPreview url="/api/documents/d-1/download" />);
        expect(screen.getByText("Loading preview…")).toBeInTheDocument();
        await vi.waitFor(() => expect(container.querySelectorAll("canvas")).toHaveLength(3));
        expect(mocks.getBytes).toHaveBeenCalledWith("/api/documents/d-1/download");
        expect(mocks.getDocument).toHaveBeenCalledWith({ data: bytes });
        expect(screen.queryByText("Loading preview…")).not.toBeInTheDocument();
    });

    it("shows the error when the preview cannot load", async () => {
        mocks.getBytes.mockRejectedValue(
            new ApiError(401, "auth.not_authenticated", "Please sign in."),
        );
        render(<PdfPreview url="/api/documents/d-1/download" />);
        expect(await screen.findByRole("alert")).toHaveTextContent("Please sign in.");
        expect(mocks.getDocument).not.toHaveBeenCalled();
    });

    it("clears already rendered pages when a later page fails", async () => {
        mocks.getBytes.mockResolvedValue(new Uint8Array([1]));
        const failingPage = {
            ...fakePage(),
            render: () => ({ promise: Promise.reject(new Error("boom")) }),
        };
        const pdf = {
            numPages: 2,
            getPage: async (pageNumber: number) => (pageNumber === 1 ? fakePage() : failingPage),
        };
        mocks.getDocument.mockReturnValue({
            promise: Promise.resolve(pdf),
            destroy: vi.fn(async () => undefined),
        });
        const { container } = render(<PdfPreview url="/api/documents/d-1/download" />);
        expect(await screen.findByRole("alert")).toBeInTheDocument();
        expect(container.querySelectorAll("canvas")).toHaveLength(0);
    });

    it("destroys the pdf document on unmount", async () => {
        mocks.getBytes.mockResolvedValue(new Uint8Array([1]));
        const { taskDestroy } = mockDocument(1);
        const { container, unmount } = render(<PdfPreview url="/api/documents/d-1/download" />);
        await vi.waitFor(() => expect(container.querySelectorAll("canvas")).toHaveLength(1));
        unmount();
        expect(taskDestroy).toHaveBeenCalled();
    });
});
