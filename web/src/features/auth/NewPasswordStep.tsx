import { useEffect, useRef, useState, type FormEvent } from "react";
import {
    chooseNewPassword,
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    type SignInResult,
} from "./authApi";
import {
    describeNewPasswordError,
    PASSWORD_LENGTH_MESSAGE,
    PASSWORD_TOO_LONG_MESSAGE,
} from "./signInErrors";
import { useSingleFlight } from "./useSingleFlight";

interface NewPasswordStepProps {
    onResult: (result: SignInResult) => void;
    // The temporary sign-in is gone: the page returns to the password step with this reason.
    onRestart: (message: string) => void;
    onBack: () => void;
}

// An error and the field it belongs to; null when neither field caused it.
interface FormError {
    message: string;
    field: "new" | "repeat" | null;
}

const INPUT = "mt-1 w-full rounded border border-slate-300 px-3 py-2";
const LABEL = "block text-sm font-medium text-slate-700";

// What is wrong with the two entries before anything is sent, or null.
function checkEntries(password: string, repeat: string): FormError | null {
    // Spread to count characters as the server does, not UTF-16 units.
    const length = [...password].length;
    if (length < PASSWORD_MIN_LENGTH) return { message: PASSWORD_LENGTH_MESSAGE, field: "new" };
    // Checked here, not with maxLength, which would cut a paste without saying so.
    if (length > PASSWORD_MAX_LENGTH) return { message: PASSWORD_TOO_LONG_MESSAGE, field: "new" };
    if (password !== repeat) return { message: "The passwords do not match.", field: "repeat" };
    return null;
}

// Step after a temporary password: choose your own, typed twice.
export function NewPasswordStep({ onResult, onRestart, onBack }: NewPasswordStepProps) {
    // Component state only: the passwords never reach a cache, storage or the URL.
    const [password, setPassword] = useState("");
    const [repeat, setRepeat] = useState("");
    const [error, setError] = useState<FormError | null>(null);
    // Keys the alert, so the same error twice in a row is a new element and is announced again.
    const [attempt, setAttempt] = useState(0);
    const headingRef = useRef<HTMLHeadingElement>(null);
    const passwordRef = useRef<HTMLInputElement>(null);
    const repeatRef = useRef<HTMLInputElement>(null);
    const { pending, run } = useSingleFlight();

    // Tells screen reader users the step changed; idempotent under Strict Mode.
    useEffect(() => {
        headingRef.current?.focus();
    }, []);

    // Shows a refusal of the server; true when the page leaves this step.
    const handleFailure = (failure: unknown): boolean => {
        const outcome = describeNewPasswordError(failure);
        if (outcome.restart) {
            onRestart(outcome.message);
            return true;
        }
        setError({ message: outcome.message, field: outcome.refused ? "new" : null });
        // A refused password is typed anew; after any other fault the entries can be sent again.
        if (outcome.refused) {
            setPassword("");
            setRepeat("");
            // On the next tick, after the lock is released and React has rendered.
            setTimeout(() => passwordRef.current?.focus(), 0);
        }
        return false;
    };

    // Checks the entries, then sends the new password once.
    const submit = (event: FormEvent) => {
        event.preventDefault();
        setAttempt((previous) => previous + 1);
        const invalid = checkEntries(password, repeat);
        if (invalid) {
            setError(invalid);
            (invalid.field === "repeat" ? repeatRef : passwordRef).current?.focus();
            return;
        }
        void run(async () => {
            setError(null);
            try {
                const result = await chooseNewPassword(password);
                setPassword("");
                setRepeat("");
                onResult(result);
                return true;
            } catch (failure) {
                return handleFailure(failure);
            }
        });
    };

    // The ids describing a field: its hint, and the error when it is the cause.
    const describedBy = (field: "new" | "repeat", hint?: string) =>
        [hint, error?.field === field ? "new-password-error" : undefined]
            .filter(Boolean)
            .join(" ") || undefined;

    return (
        <form
            onSubmit={submit}
            noValidate
            className="w-full max-w-sm space-y-4 rounded-lg bg-white p-6 shadow"
        >
            <h1
                ref={headingRef}
                tabIndex={-1}
                className="text-xl font-semibold text-slate-900 outline-none"
            >
                Choose your password
            </h1>
            <p className="text-sm text-slate-700">
                Your temporary password worked. Choose your own to continue.
            </p>
            {error && (
                <p
                    key={attempt}
                    id="new-password-error"
                    role="alert"
                    className="rounded bg-red-50 p-2 text-sm text-red-700"
                >
                    {error.message}
                </p>
            )}
            <div>
                <label htmlFor="new-password" className={LABEL}>
                    New password
                </label>
                <input
                    id="new-password"
                    ref={passwordRef}
                    type="password"
                    autoComplete="new-password"
                    aria-invalid={error?.field === "new" ? true : undefined}
                    aria-describedby={describedBy("new", "new-password-hint")}
                    // readOnly, not disabled: focus is not lost while sending.
                    readOnly={pending}
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                    className={INPUT}
                />
                <p id="new-password-hint" className="mt-1 text-sm text-slate-700">
                    {PASSWORD_LENGTH_MESSAGE}
                </p>
            </div>
            <div>
                <label htmlFor="repeat-password" className={LABEL}>
                    Repeat new password
                </label>
                <input
                    id="repeat-password"
                    ref={repeatRef}
                    type="password"
                    autoComplete="new-password"
                    aria-invalid={error?.field === "repeat" ? true : undefined}
                    aria-describedby={describedBy("repeat")}
                    readOnly={pending}
                    value={repeat}
                    onChange={(event) => setRepeat(event.target.value)}
                    className={INPUT}
                />
            </div>
            <button
                type="submit"
                disabled={pending}
                className="w-full rounded bg-slate-900 px-3 py-2 text-white disabled:opacity-60"
            >
                {pending ? "Checking..." : "Continue"}
            </button>
            <button
                type="button"
                disabled={pending}
                onClick={onBack}
                className="text-sm text-slate-700 underline disabled:opacity-60"
            >
                Back to sign in
            </button>
        </form>
    );
}
