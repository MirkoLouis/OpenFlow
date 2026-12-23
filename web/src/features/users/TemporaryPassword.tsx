import { useEffect, useRef, type ReactNode } from "react";
import { useCopyText } from "../../lib/useCopyText";

interface TemporaryPasswordProps {
    username: string;
    password: string;
    // The control that leaves this view.
    children: ReactNode;
}

// Shows a new temporary password this once; whoever renders it holds it in component state only.
export function TemporaryPassword({ username, password, children }: TemporaryPasswordProps) {
    const headingRef = useRef<HTMLHeadingElement>(null);
    const clipboard = useCopyText("Could not copy. Select the password and copy it.");

    // Screen readers read the heading with the password and the note; idempotent in Strict Mode.
    useEffect(() => {
        headingRef.current?.focus();
    }, []);

    return (
        <section className="w-full max-w-sm space-y-4 rounded-lg bg-white p-6 shadow">
            <h1
                ref={headingRef}
                tabIndex={-1}
                aria-describedby="temporary-password temporary-password-note"
                className="text-xl font-semibold text-slate-900 outline-none"
            >
                Temporary password for {username}
            </h1>
            <p id="temporary-password" className="font-mono text-lg text-slate-900">
                {password}
            </p>
            <div className="flex items-center gap-2">
                {clipboard.available && (
                    <button
                        type="button"
                        onClick={() => void clipboard.copy(password)}
                        className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700"
                    >
                        Copy
                    </button>
                )}
                <span role="status" className="text-sm text-slate-700">
                    {clipboard.result}
                </span>
            </div>
            <p id="temporary-password-note" className="text-sm text-slate-700">
                They choose their own at the first sign-in. Valid for 7 days.
            </p>
            {children}
        </section>
    );
}
