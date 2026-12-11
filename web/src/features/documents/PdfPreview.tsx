import { GlobalWorkerOptions, getDocument } from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useEffect, useRef, useState } from "react";
import { apiClient } from "../../lib/apiClient";
import { errorMessage } from "../../lib/apiErrors";

GlobalWorkerOptions.workerSrc = workerUrl;

// Width used when the container has no layout yet (e.g. before it is visible).
const FALLBACK_WIDTH = 600;

type PreviewState =
    { status: "loading" } | { status: "ready" } | { status: "error"; message: string };

// Keyed by url so a new url remounts the body with fresh loading state and an empty container.
export default function PdfPreview({ url }: { url: string }) {
    return <PdfPreviewBody key={url} url={url} />;
}

// Fetches the PDF through the API client (cookies) and renders one canvas per page with pdf.js.
function PdfPreviewBody({ url }: { url: string }) {
    const pagesRef = useRef<HTMLDivElement>(null);
    const [state, setState] = useState<PreviewState>({ status: "loading" });

    // Loads and renders the document; the cleanup cancels the work and destroys pdf.js objects.
    useEffect(() => {
        let cancelled = false;
        let loadingTask: ReturnType<typeof getDocument> | null = null;
        const container = pagesRef.current;

        async function load() {
            if (!container) return;
            try {
                const data = await apiClient.getBytes(url);
                if (cancelled) return;
                // pdf.js 6.x has no eval code path, so there is no isEvalSupported flag to set.
                loadingTask = getDocument({ data });
                const pdf = await loadingTask.promise;
                const width = container.clientWidth || FALLBACK_WIDTH;
                const pixelRatio = window.devicePixelRatio || 1;
                // One canvas per page, in order.
                for (let pageNumber = 1; pageNumber <= pdf.numPages; pageNumber += 1) {
                    const page = await pdf.getPage(pageNumber);
                    if (cancelled) return;
                    const baseWidth = page.getViewport({ scale: 1 }).width;
                    const viewport = page.getViewport({ scale: (width / baseWidth) * pixelRatio });
                    const canvas = document.createElement("canvas");
                    canvas.width = Math.floor(viewport.width);
                    canvas.height = Math.floor(viewport.height);
                    canvas.style.width = "100%";
                    canvas.className = "mb-2 border border-slate-200";
                    container.appendChild(canvas);
                    await page.render({ canvas, viewport }).promise;
                }
                if (!cancelled) setState({ status: "ready" });
            } catch (error) {
                if (cancelled) return;
                // Drop canvases from a render that failed half way.
                container.replaceChildren();
                setState({
                    status: "error",
                    message: errorMessage(error, "Could not display the preview."),
                });
            }
        }

        void load();
        return () => {
            cancelled = true;
            // Destroying the loading task also destroys its document (PDFDocumentProxy has no
            // destroy of its own in pdfjs-dist 6) and ends the worker.
            void loadingTask?.destroy();
            container?.replaceChildren();
        };
    }, [url]);

    return (
        <div>
            {state.status === "loading" && <p role="status">Loading preview…</p>}
            {state.status === "error" && (
                <p role="alert" className="rounded bg-red-50 p-3 text-red-700">
                    {state.message}
                </p>
            )}
            <div ref={pagesRef} />
        </div>
    );
}
