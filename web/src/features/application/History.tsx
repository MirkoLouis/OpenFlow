import type { HistoryEntry } from "./queries";

// Formats an ISO timestamp for display in the user's locale.
function formatTime(iso: string): string {
    return new Date(iso).toLocaleString();
}

// Stage history, newest first.
export function History({ entries }: { entries: HistoryEntry[] }) {
    // Empty state.
    if (entries.length === 0) return <p className="text-sm text-slate-500">No history yet.</p>;

    return (
        <ul aria-label="Stage history" className="space-y-2">
            {[...entries].reverse().map((entry) => (
                <li key={entry.id} className="rounded bg-slate-50 p-2 text-sm">
                    <p className="font-medium text-slate-900">
                        {entry.from_stage_name
                            ? `${entry.from_stage_name} → ${entry.to_stage_name}`
                            : entry.to_stage_name}
                        {entry.gate_overridden && (
                            <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-900">
                                Gate overridden
                            </span>
                        )}
                    </p>
                    <p className="text-slate-600">
                        {entry.actor?.display_name ?? "System"} · {formatTime(entry.at)}
                    </p>
                    {entry.reason && <p className="text-slate-700">{entry.reason}</p>}
                </li>
            ))}
        </ul>
    );
}
