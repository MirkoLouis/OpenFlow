import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, Outlet, useNavigate } from "react-router";
import { logout } from "../features/auth/authApi";
import { forgetSession } from "../features/auth/useSwitchUser";
import { useMe } from "../features/auth/useMe";
import { NotificationBell } from "../features/notifications/NotificationBell";
import { useDemoInfo } from "../features/tour/demoInfo";
import { TourPanel } from "../features/tour/TourPanel";

// Authenticated layout: header with org, user, roles and logout; child routes render in the Outlet.
export function AppShell() {
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const { data: me } = useMe();
    // Null unless the server runs the demo tour (the normal case is no tour).
    const demo = useDemoInfo();

    const logoutMutation = useMutation({
        mutationFn: logout,
        onSuccess: async () => {
            // Drop every cached query without refetching, so the next user never sees this
            // session's data and the still-mounted shell cannot re-create /me.
            forgetSession(queryClient);
            await navigate("/login", { replace: true });
        },
    });

    // RequireAuth guarantees a session before the shell renders.
    if (!me) return null;

    return (
        <div className="min-h-screen bg-slate-50">
            <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-6 py-3">
                <span className="font-semibold text-slate-900">{me.org.name}</span>
                <nav className="flex gap-4 text-sm text-slate-700">
                    <Link to="/jobs">Jobs</Link>
                    {/* Operations is for users who may view the job queue. */}
                    {me.permissions["jobs.view"] && <Link to="/operations">Operations</Link>}
                    {/* Users is for users who may see who works here. */}
                    {me.permissions["user.view"] && <Link to="/users">Users</Link>}
                </nav>
                <div className="flex flex-wrap items-center gap-4 text-sm text-slate-700">
                    <NotificationBell />
                    <Link to="/account" className="underline">
                        {me.user.display_name} ({me.user.username})
                    </Link>
                    <span>{me.roles.join(", ")}</span>
                    <button
                        type="button"
                        onClick={() => logoutMutation.mutate()}
                        disabled={logoutMutation.isPending}
                        className="rounded border border-slate-300 px-3 py-1 disabled:opacity-60"
                    >
                        Logout
                    </button>
                </div>
            </header>
            {logoutMutation.isError && (
                <p role="alert" className="px-6 py-2 text-sm text-red-700">
                    Logout failed. Please try again.
                </p>
            )}
            {/* The tour panel sits left of the content, or above it below Tailwind's lg. */}
            <div className="flex flex-col lg:flex-row">
                {demo && <TourPanel key={me.user.id} demo={demo} />}
                <main className="min-w-0 flex-1 p-6">
                    <Outlet />
                </main>
            </div>
        </div>
    );
}

// Empty-state body shown at the shell's index route until later phases add pages.
export function EmptyState() {
    return <p className="text-slate-500">Nothing here yet</p>;
}
