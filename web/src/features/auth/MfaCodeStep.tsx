import { useState } from "react";
import { verifyMfaCode, type Me } from "./authApi";
import { CodeForm } from "./CodeForm";
import { useSingleFlight } from "./useSingleFlight";

interface MfaCodeStepProps {
    onSignedIn: (me: Me) => void;
    onRestart: (message: string) => void;
    onBack: () => void;
}

const LINK_BUTTON = "text-sm text-slate-700 underline disabled:opacity-60";

// Second step of sign-in: a code from the authenticator app, or a recovery code.
export function MfaCodeStep({ onSignedIn, onRestart, onBack }: MfaCodeStepProps) {
    const [useRecovery, setUseRecovery] = useState(false);
    // Owned here so Back and the toggle stay off until the answer is there.
    const { pending, run } = useSingleFlight();

    // Sends the code; success hands the session to the page.
    const submit = async (code: string): Promise<boolean> => {
        onSignedIn(await verifyMfaCode(code));
        return true;
    };

    return (
        <section className="w-full max-w-sm space-y-4 rounded-lg bg-white p-6 shadow">
            <h1 className="text-xl font-semibold text-slate-900">Enter your code</h1>
            <p id="mfa-code-hint" className="text-sm text-slate-700">
                {useRecovery
                    ? "Enter one of your recovery codes. Each works once."
                    : "Open your authenticator app and enter the 6-digit code it shows."}
            </p>
            {/* Keyed by mode so switching empties the field and focuses the new one. */}
            <CodeForm
                key={useRecovery ? "recovery" : "code"}
                id="mfa-code"
                label={useRecovery ? "Recovery code" : "6-digit code"}
                submitLabel="Sign in"
                inputMode={useRecovery ? "text" : "numeric"}
                autoComplete={useRecovery ? "off" : "one-time-code"}
                focusOnMount
                describedBy="mfa-code-hint"
                pending={pending}
                run={run}
                onSubmit={submit}
                onRestart={onRestart}
            />
            <div className="flex flex-col items-start gap-2">
                <button
                    type="button"
                    disabled={pending}
                    onClick={() => setUseRecovery((current) => !current)}
                    className={LINK_BUTTON}
                >
                    {useRecovery ? "Use an authenticator code" : "Use a recovery code"}
                </button>
                <button type="button" disabled={pending} onClick={onBack} className={LINK_BUTTON}>
                    Back to sign in
                </button>
            </div>
        </section>
    );
}
