import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router";
import { useMe } from "./useMe";
import { useSessionWatch } from "./useSessionWatch";

// Gate for authenticated routes: loading and error states, redirect to login when logged out.
export function RequireAuth({ children }: { children: ReactNode }) {
    const location = useLocation();
    const { data, isPending, isError, refetch } = useMe();

    // Loading state while the session is being checked.
    if (isPending) {
        return (
            <p role="status" className="p-8 text-slate-600">
                Loading...
            </p>
        );
    }

    // Error state (anything but 401) with a retry button. A later check that fails keeps the
    // page: what it shows, a change just saved included, must not be torn down.
    if (isError && data === undefined) {
        return (
            <div role="alert" className="p-8">
                <p className="text-red-700">Could not load your session.</p>
                <button
                    type="button"
                    onClick={() => void refetch()}
                    className="mt-3 rounded bg-slate-900 px-3 py-1.5 text-white"
                >
                    Retry
                </button>
            </div>
        );
    }

    // Logged out: send to login, remembering where the user wanted to go.
    if (data === null) {
        const next = encodeURIComponent(location.pathname + location.search + location.hash);
        return <Navigate to={`/login?next=${next}`} replace />;
    }

    return <WatchedSession>{children}</WatchedSession>;
}

// The pages of a signed-in user, watched for the end of their session.
function WatchedSession({ children }: { children: ReactNode }) {
    useSessionWatch();
    return <>{children}</>;
}
