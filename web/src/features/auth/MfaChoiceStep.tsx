import { useEffect, useRef, useState, type FormEvent } from "react";
import { chooseMfa, type SignInResult } from "./authApi";
import { describeCodeError } from "./signInErrors";
import { useSingleFlight } from "./useSingleFlight";

interface MfaChoiceStepProps {
    onResult: (result: SignInResult) => void;
    // The sign-in is gone: the page returns to the password step with this reason.
    onRestart: (message: string) => void;
    onBack: () => void;
}

const CHOICES = [
    {
        id: "mfa-require",
        required: true,
        label: "Require a code",
        hint: "A stolen password alone does not open your account.",
    },
    {
        id: "mfa-free",
        required: false,
        label: "Do not require it",
        hint: "You can still turn it on later on your account page.",
    },
];

// Step at the first owner's first sign-in: whether their own account requires a code.
export function MfaChoiceStep({ onResult, onRestart, onBack }: MfaChoiceStepProps) {
    // Null until they choose: neither answer is suggested.
    const [required, setRequired] = useState<boolean | null>(null);
    const [error, setError] = useState<string | null>(null);
    // Keys the alert, so the same error twice in a row is a new element and is announced again.
    const [attempt, setAttempt] = useState(0);
    const headingRef = useRef<HTMLHeadingElement>(null);
    const firstRef = useRef<HTMLInputElement>(null);
    const { pending, run } = useSingleFlight();

    // Tells screen reader users the step changed; idempotent under Strict Mode.
    useEffect(() => {
        headingRef.current?.focus();
    }, []);

    // Sends the answer once; the page decides what follows.
    const submit = (event: FormEvent) => {
        event.preventDefault();
        setAttempt((previous) => previous + 1);
        if (required === null) {
            setError("Choose one of the two.");
            firstRef.current?.focus();
            return;
        }
        void run(async () => {
            setError(null);
            try {
                onResult(await chooseMfa(required));
                return true;
            } catch (failure) {
                const outcome = describeCodeError(failure);
                if (outcome.restart) onRestart(outcome.message);
                else setError(outcome.message);
                return outcome.restart;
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
                ref={headingRef}
                tabIndex={-1}
                className="text-xl font-semibold text-slate-900 outline-none"
            >
                Protect your account
            </h1>
            {error && (
                <p
                    key={attempt}
                    role="alert"
                    className="rounded bg-red-50 p-2 text-sm text-red-700"
                >
                    {error}
                </p>
            )}
            <fieldset className="space-y-3">
                <legend className="mb-3 text-sm text-slate-700">
                    You can change access and export personal data. Should signing in to your
                    account need a code from your phone?
                </legend>
                {CHOICES.map((choice, index) => (
                    <div key={choice.id}>
                        <label className="flex items-center gap-2 text-sm font-medium text-slate-700">
                            <input
                                ref={index === 0 ? firstRef : undefined}
                                type="radio"
                                name="mfa-choice"
                                checked={required === choice.required}
                                disabled={pending}
                                aria-describedby={choice.id}
                                onChange={() => setRequired(choice.required)}
                            />
                            {choice.label}
                        </label>
                        <p id={choice.id} className="ml-6 text-sm text-slate-700">
                            {choice.hint}
                        </p>
                    </div>
                ))}
            </fieldset>
            <p className="text-sm text-slate-700">
                Afterwards, only another administrator can change this.
            </p>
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
