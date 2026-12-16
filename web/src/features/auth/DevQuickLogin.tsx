import { SAMPLE_ACCOUNTS, sampleUsername } from "./sampleAccounts";

interface DevQuickLoginProps {
    password: string | undefined;
    onPick: (username: string, password: string) => void;
    title?: string;
    disabled?: boolean;
}

// Dev-server-only buttons that fill a demo user's credentials; the user still signs in.
export function DevQuickLogin({
    password,
    onPick,
    title = "Dev quick login",
    disabled = false,
}: DevQuickLoginProps) {
    // Without the demo password (e.g. `npm run dev` outside nix) there is nothing to fill.
    if (!password) return null;

    return (
        <section
            aria-label={title}
            className="w-full max-w-sm rounded-lg border border-dashed border-slate-300 p-4"
        >
            <h2 className="text-sm font-medium text-slate-700">{title}</h2>
            <div className="mt-2 flex flex-wrap gap-2">
                {/* One fill-only button per demo user. */}
                {SAMPLE_ACCOUNTS.map((user) => (
                    <button
                        key={user.key}
                        type="button"
                        disabled={disabled}
                        onClick={() => onPick(sampleUsername(user.key), password)}
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-sm text-slate-700"
                    >
                        {user.label}
                    </button>
                ))}
            </div>
        </section>
    );
}
