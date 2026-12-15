import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { describeCodeError } from "./signInErrors";

interface CodeFormProps {
    id: string;
    label: string;
    submitLabel: string;
    inputMode: "numeric" | "text";
    autoComplete: string;
    // Whether the field takes focus when the form appears; steps with a heading focus that instead.
    focusOnMount: boolean;
    describedBy?: string;
    // The step's single-flight lock, owned by the step so its other buttons can follow it.
    pending: boolean;
    run: (task: () => Promise<boolean | void>) => Promise<void>;
    // Sends the code; resolves true when the step is done (the page is about to move on).
    onSubmit: (code: string) => Promise<boolean>;
    // The sign-in challenge is gone: the page returns to the password step with this reason.
    onRestart: (message: string) => void;
    children?: ReactNode;
}

// One code field with its submit button and error line, shared by the code and setup steps.
// The text is sent as typed: the server ignores spaces, dashes and case.
export function CodeForm(props: CodeFormProps) {
    const { id, label, submitLabel, inputMode, autoComplete, focusOnMount, describedBy } = props;
    const [code, setCode] = useState("");
    const [error, setError] = useState<string | null>(null);
    const inputRef = useRef<HTMLInputElement>(null);
    const { pending, run } = props;
    const errorId = `${id}-error`;
    const fieldDescription = [describedBy, error ? errorId : undefined].filter(Boolean).join(" ");

    // Focusing is idempotent, so Strict Mode's second effect run does no harm.
    useEffect(() => {
        if (focusOnMount) inputRef.current?.focus();
    }, [focusOnMount]);

    // Sends the code; a failure keeps the step, empties the field and puts the cursor back in it.
    const submit = (event: FormEvent) => {
        event.preventDefault();
        if (code.trim() === "") {
            setError("Enter your code.");
            inputRef.current?.focus();
            return;
        }
        void run(async () => {
            setError(null);
            try {
                return await props.onSubmit(code);
            } catch (failure) {
                const outcome = describeCodeError(failure);
                if (outcome.restart) {
                    props.onRestart(outcome.message);
                    return true;
                }
                setError(outcome.message);
                setCode("");
                // Focus on the next tick, after the lock is released and React has rendered.
                setTimeout(() => inputRef.current?.focus(), 0);
                return false;
            }
        });
    };

    return (
        <form onSubmit={submit} noValidate className="space-y-3">
            {error && (
                <p id={errorId} role="alert" className="rounded bg-red-50 p-2 text-sm text-red-700">
                    {error}
                </p>
            )}
            <div>
                <label htmlFor={id} className="block text-sm font-medium text-slate-700">
                    {label}
                </label>
                <input
                    id={id}
                    ref={inputRef}
                    type="text"
                    inputMode={inputMode}
                    autoComplete={autoComplete}
                    autoCapitalize="off"
                    spellCheck={false}
                    aria-invalid={error ? true : undefined}
                    aria-describedby={fieldDescription || undefined}
                    // readOnly, not disabled: typed text stays and focus is not lost while sending.
                    readOnly={pending}
                    value={code}
                    onChange={(event) => setCode(event.target.value)}
                    className="mt-1 w-full rounded border border-slate-300 px-3 py-2"
                />
            </div>
            {props.children}
            <button
                type="submit"
                disabled={pending}
                className="w-full rounded bg-slate-900 px-3 py-2 text-white disabled:opacity-60"
            >
                {pending ? "Checking..." : submitLabel}
            </button>
        </form>
    );
}
