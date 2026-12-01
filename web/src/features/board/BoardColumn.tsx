import { ApplicationCard } from "./ApplicationCard";
import type { BoardColumnData } from "./queries";

// One stage column: its name, applicant count and cards.
export function BoardColumn({ jobId, column }: { jobId: string; column: BoardColumnData }) {
    const headingId = `column-${column.stage_key}`;
    return (
        <section aria-labelledby={headingId} className="w-64 shrink-0 rounded-lg bg-slate-100 p-3">
            <h2 id={headingId} className="mb-3 text-sm font-semibold text-slate-700">
                {column.name} ({column.applications.length})
            </h2>
            <div className="space-y-2">
                {column.applications.length === 0 && (
                    <p className="text-sm text-slate-500">No applicants</p>
                )}
                {column.applications.map((card) => (
                    <ApplicationCard key={card.id} jobId={jobId} card={card} />
                ))}
            </div>
        </section>
    );
}
