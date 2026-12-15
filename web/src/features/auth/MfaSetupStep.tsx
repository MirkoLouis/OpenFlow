import { useEffect, useRef } from "react";
import { CodeForm } from "./CodeForm";
import { useSingleFlight } from "./useSingleFlight";

interface MfaSetupStepProps {
    secret: string;
    qrDataUri: string;
    submitLabel: string;
    backLabel: string;
    // Sends the first code; resolves when the page has moved on to the recovery codes.
    confirm: (code: string) => Promise<void>;
    onRestart: (message: string) => void;
    onBack: () => void;
}

// Writes the secret in groups of four, as authenticator apps show it.
function groupSecret(secret: string): string {
    return secret.match(/.{1,4}/g)?.join(" ") ?? secret;
}

// Shows a new authenticator key and asks for its first code, at sign-in and on the account page.
export function MfaSetupStep(props: MfaSetupStepProps) {
    const headingRef = useRef<HTMLHeadingElement>(null);
    // Owned here so Back stays off until the answer is there.
    const { pending, run } = useSingleFlight();

    // Tells screen reader users the step changed; idempotent under Strict Mode.
    useEffect(() => {
        headingRef.current?.focus();
    }, []);

    // Confirms the authenticator; a right code ends this step.
    const submit = async (code: string): Promise<boolean> => {
        await props.confirm(code);
        return true;
    };

    return (
        <section className="w-full max-w-sm space-y-4 rounded-lg bg-white p-6 shadow">
            <h1
                ref={headingRef}
                tabIndex={-1}
                className="text-xl font-semibold text-slate-900 outline-none"
            >
                Set up your authenticator app
            </h1>
            <p className="text-sm text-slate-700">
                1. Scan this with your authenticator app, or type the key.
            </p>
            {/* A data URI in an <img> never runs scripts; the value is checked in authApi. */}
            <img
                src={props.qrDataUri}
                alt="QR code for your authenticator app"
                className="mx-auto h-44 w-44"
            />
            <p className="text-center font-mono text-sm tracking-wider text-slate-900">
                {groupSecret(props.secret)}
            </p>
            <p className="text-sm text-slate-700">2. Type the code the app shows.</p>
            <CodeForm
                id="mfa-setup-code"
                label="Code from your app"
                submitLabel={props.submitLabel}
                inputMode="numeric"
                autoComplete="one-time-code"
                focusOnMount={false}
                pending={pending}
                run={run}
                onSubmit={submit}
                onRestart={props.onRestart}
            />
            <button
                type="button"
                disabled={pending}
                onClick={props.onBack}
                className="text-sm text-slate-700 underline disabled:opacity-60"
            >
                {props.backLabel}
            </button>
        </section>
    );
}
