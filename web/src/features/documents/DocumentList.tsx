import { Suspense, lazy, useState } from "react";
import { Dialog } from "../../components/Dialog";
import { QueryStatus, hasNoData } from "../../components/QueryStatus";
import { useApplicationDocuments, type DocumentItem } from "./queries";

// pdf.js loads only when a preview is first opened, keeping it out of the main bundle.
const PdfPreview = lazy(() => import("./PdfPreview"));

// "appointment_paper" -> "Appointment paper".
function documentLabel(templateKey: string): string {
    const words = templateKey.replaceAll("_", " ").trim();
    return words.charAt(0).toUpperCase() + words.slice(1);
}

// One row: label, created date, size, optional Preview button and a Download link.
function DocumentRow({ item, onPreview }: { item: DocumentItem; onPreview: () => void }) {
    return (
        <li className="flex items-center justify-between gap-3 text-sm">
            <div>
                <p className="font-medium text-slate-900">{documentLabel(item.template_key)}</p>
                <p className="text-slate-600">
                    {new Date(item.created_at).toLocaleString()} · {Math.ceil(item.size / 1024)} KB
                </p>
            </div>
            <div className="flex shrink-0 items-center gap-3">
                {/* Only PDFs have a preview url. */}
                {item.preview_url && (
                    <button type="button" onClick={onPreview} className="underline">
                        Preview
                    </button>
                )}
                <a href={item.download_url} download className="underline">
                    Download
                </a>
            </div>
        </li>
    );
}

// Documents section of the application panel, with a PDF preview dialog.
export function DocumentList({ applicationId }: { applicationId: string }) {
    const documentsQuery = useApplicationDocuments(applicationId, true);
    const [previewed, setPreviewed] = useState<DocumentItem | null>(null);
    const documents = documentsQuery.data;

    // Loading or error state.
    if (hasNoData(documentsQuery) || !documents) {
        return <QueryStatus query={documentsQuery} what="the documents" />;
    }
    if (documents.length === 0) {
        return <p className="text-sm text-slate-600">No documents yet.</p>;
    }
    return (
        <>
            <ul className="space-y-2">
                {documents.map((item) => (
                    <DocumentRow key={item.id} item={item} onPreview={() => setPreviewed(item)} />
                ))}
            </ul>
            <Dialog
                open={previewed !== null}
                onClose={() => setPreviewed(null)}
                title={previewed ? documentLabel(previewed.template_key) : ""}
            >
                {previewed?.preview_url && (
                    <Suspense fallback={<p role="status">Loading preview…</p>}>
                        <PdfPreview url={previewed.preview_url} />
                    </Suspense>
                )}
            </Dialog>
        </>
    );
}
