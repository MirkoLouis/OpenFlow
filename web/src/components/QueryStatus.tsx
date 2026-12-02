interface QueryStatusProps {
    query: { isPending: boolean; isError: boolean; refetch: () => unknown };
    // Noun phrase used in the messages, e.g. "the board".
    what: string;
}

// Shared loading and error states of a query; render it while the query has no data.
export function QueryStatus({ query, what }: QueryStatusProps) {
    // Loading state while the first request is in flight.
    if (query.isPending) {
        return (
            <p role="status" className="text-slate-600">
                Loading...
            </p>
        );
    }
    // Error state with an explicit retry (queries do not retry on their own).
    if (query.isError) {
        return (
            <div role="alert" className="rounded bg-red-50 p-3">
                <p className="text-red-700">Could not load {what}.</p>
                <button
                    type="button"
                    onClick={() => void query.refetch()}
                    className="mt-2 rounded bg-slate-900 px-3 py-1.5 text-white"
                >
                    Retry
                </button>
            </div>
        );
    }
    return null;
}

// True while the query has no data to show (loading or failed).
export function hasNoData(query: { isPending: boolean; isError: boolean }): boolean {
    return query.isPending || query.isError;
}
