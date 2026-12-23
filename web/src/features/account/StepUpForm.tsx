import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useSingleFlight } from "../auth/useSingleFlight";
import type { StepUp } from "./accountApi";
import { describeStepUpError } from "./stepUpErrors";

interface StepUpFormProps {
    title: string;
    // What this change does.
    explanation?: string;
    // Said where the change also signs out other sessions.
    signOutNotice?: string;
    // What is about to be saved, shown above the password.
    children?: ReactNode;
    // Button labels, where "Continue" and "Cancel" do not fit.
    submitLabel?: string;
    cancelLabel?: string;
    // False while there is no authenticator to take a code from.
    needsCode: boolean;
    // Carries out the change; resolves when the page has moved on.
    onSubmit: (stepUp: StepUp) => Promise<void>;
    onCancel: () => void;
    // The overview was out of date: show it again with current data.
    onOutdated: () => Promise<void>;
    // This session's token is no longer valid.
    onSignedOut: () => Promise<void>;
}

const INPUT = "mt-1 w-full rounded border border-slate-300 px-3 py-2";
const LABEL = "block text-sm font-medium text-slate-700";

// Asks for the password again, and for a code where needed, before a sensitive change.
export function StepUpForm(props: StepUpFormProps) {
    const { needsCode } = props;
    const [password, setPassword] = useState("");
    const [code, setCode] = useState("");
    const [error, setError] = useState<string | null>(null);
    const passwordRef = useRef<HTMLInputElement>(null);
    const codeRef = useRef<HTMLInputElement>(null);
    const { pending, run } = useSingleFlight();

    // Focusing is idempotent, so Strict Mode's second effect run does no harm.
    useEffect(() => {
        passwordRef.current?.focus();
    }, []);

    // Handles a failure; true when the page moves on and the form stays locked.
    const handleFailure = async (failure: unknown): Promise<boolean> => {
        const outcome = describeStepUpError(failure);
        if (outcome.kind === "outdated") {
            await props.onOutdated();
            return true;
        }
        if (outcome.kind === "signed-out") {
            await props.onSignedOut();
            return true;
        }
        setError(outcome.message);
        if (outcome.field === "password") setPassword("");
        if (outcome.field === "code") setCode("");
        const wrongField = outcome.field === "code" ? codeRef : passwordRef;
        // On the next tick, after the lock is released and React has rendered.
        if (outcome.field) setTimeout(() => wrongField.current?.focus(), 0);
        return false;
    };

    // Sends what was typed; the password stays in this component only.
    const submit = (event: FormEvent) => {
        event.preventDefault();
        if (password === "" || (needsCode && code.trim() === "")) {
            setError(needsCode ? "Enter your password and a code." : "Enter your password.");
            return;
        }
        void run(async () => {
            setError(null);
            try {
                await props.onSubmit(needsCode ? { password, code } : { password });
                return true;
            } catch (failure) {
                return await handleFailure(failure);
            }
        });
    };

    return (
        <form
            onSubmit={submit}
            noValidate
            className="w-full max-w-sm space-y-4 rounded-lg bg-white p-6 shadow"
        >
            <h1
                // Focusable for pages that move the focus to the step's heading.
                tabIndex={-1}
                className="text-xl font-semibold text-slate-900 outline-none"
            >
                {props.title}
            </h1>
            {props.explanation && <p className="text-sm text-slate-700">{props.explanation}</p>}
            {props.signOutNotice && <p className="text-sm text-slate-700">{props.signOutNotice}</p>}
            {props.children}
            {error && (
                <p
                    id="step-up-error"
                    role="alert"
                    className="rounded bg-red-50 p-2 text-sm text-red-700"
                >
                    {error}
                </p>
            )}
            <div>
                <label htmlFor="step-up-password" className={LABEL}>
                    Password
                </label>
                <input
                    id="step-up-password"
                    ref={passwordRef}
                    type="password"
                    autoComplete="current-password"
                    aria-describedby={error ? "step-up-error" : undefined}
                    // readOnly, not disabled: focus is not lost while sending.
                    readOnly={pending}
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                    className={INPUT}
                />
            </div>
            {needsCode && (
                <div>
                    <label htmlFor="step-up-code" className={LABEL}>
                        Code from your app or a recovery code
                    </label>
                    <input
                        id="step-up-code"
                        ref={codeRef}
                        type="text"
                        autoComplete="one-time-code"
                        autoCapitalize="off"
                        spellCheck={false}
                        aria-describedby={error ? "step-up-error" : undefined}
                        readOnly={pending}
                        value={code}
                        onChange={(event) => setCode(event.target.value)}
                        className={INPUT}
                    />
                </div>
            )}
            <div className="flex gap-2">
                <button
                    type="submit"
                    disabled={pending}
                    className="rounded bg-slate-900 px-3 py-2 text-white disabled:opacity-60"
                >
                    {pending ? "Checking..." : (props.submitLabel ?? "Continue")}
                </button>
                <button
                    type="button"
                    disabled={pending}
                    onClick={props.onCancel}
                    className="rounded border border-slate-300 px-3 py-2 text-slate-700 disabled:opacity-60"
                >
                    {props.cancelLabel ?? "Cancel"}
                </button>
            </div>
        </form>
    );
}
