// Demo users seeded by `openflow seed-demo`; keys are logins, labels mirror the display names.
export const DEV_QUICK_LOGIN_USERS: ReadonlyArray<{ key: string; label: string }> = [
    { key: "owner", label: "Owner" },
    { key: "hr_admin", label: "HR admin" },
    { key: "recruiter", label: "Recruiter" },
    { key: "hiring_manager", label: "Hiring manager" },
    { key: "evaluator", label: "Evaluator" },
    { key: "viewer", label: "Viewer" },
    // On no job team: sees no assigned jobs and gets no notifications.
    { key: "evaluator2", label: "Evaluator 2" },
];

// Domain of the first demo org's users (`<login>@demo-a.test`).
const DEMO_EMAIL_DOMAIN = "demo-a.test";

interface DevQuickLoginProps {
    password: string | undefined;
    onPick: (email: string, password: string) => void;
}

// Dev-server-only buttons that fill a demo user's credentials; the user still signs in.
export function DevQuickLogin({ password, onPick }: DevQuickLoginProps) {
    // Without the demo password (e.g. `npm run dev` outside nix) there is nothing to fill.
    if (!password) return null;

    return (
        <section
            aria-label="Dev quick login"
            className="w-full max-w-sm rounded-lg border border-dashed border-slate-300 p-4"
        >
            <h2 className="text-sm font-medium text-slate-700">Dev quick login</h2>
            <div className="mt-2 flex flex-wrap gap-2">
                {/* One fill-only button per demo user. */}
                {DEV_QUICK_LOGIN_USERS.map((user) => (
                    <button
                        key={user.key}
                        type="button"
                        onClick={() => onPick(`${user.key}@${DEMO_EMAIL_DOMAIN}`, password)}
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-700"
                    >
                        {user.label}
                    </button>
                ))}
            </div>
        </section>
    );
}
