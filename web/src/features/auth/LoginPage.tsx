import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { confirmMfaSetup, type Me, type SignInResult } from "./authApi";
import { MfaChoiceStep } from "./MfaChoiceStep";
import { MfaCodeStep } from "./MfaCodeStep";
import { MfaSetupStep } from "./MfaSetupStep";
import { NewPasswordStep } from "./NewPasswordStep";
import { resolveNextPath } from "./nextPath";
import { PasswordStep } from "./PasswordStep";
import { RecoveryCodesStep } from "./RecoveryCodesStep";
import { startSession } from "./useSwitchUser";

// Which step the page shows. It lives in component state only: a reload returns to the password,
// and the secret and recovery codes never reach the query cache, the mutation cache or storage.
type Step =
    | { kind: "password"; notice: string | null; returned: boolean }
    | { kind: "new-password" }
    | { kind: "mfa-choice" }
    | { kind: "code" }
    | { kind: "setup"; secret: string; qrDataUri: string }
    | { kind: "recovery"; me: Me; codes: string[] };

const FIRST_STEP: Step = { kind: "password", notice: null, returned: false };

// The steps of signing in; on success caches the session and follows ?next=.
export function LoginPage() {
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const [searchParams] = useSearchParams();
    const [step, setStep] = useState<Step>(FIRST_STEP);
    // Set in an effect so Strict Mode's mount, unmount, mount ends with true.
    const mounted = useRef(false);
    useEffect(() => {
        mounted.current = true;
        return () => {
            mounted.current = false;
        };
    }, []);

    // Starts the session in the cache and leaves for the app. After setup this waits for Continue:
    // the cookie already exists, but the recovery codes must stay on screen until then.
    const leave = (me: Me) => {
        // A late answer after the page is gone must not start a session or navigate.
        if (!mounted.current) return;
        startSession(queryClient, me);
        void navigate(resolveNextPath(searchParams.get("next")), { replace: true });
    };

    // Back to the empty password form, with the reason when there is one.
    const toPassword = (notice: string | null) =>
        setStep({ kind: "password", notice, returned: true });

    // Moves on from a password step according to what the server asks for next.
    const onPasswordResult = (result: SignInResult) => {
        if (result.status === "signed_in") return leave(result.me);
        if (result.status === "new_password") return setStep({ kind: "new-password" });
        if (result.status === "mfa_choice") return setStep({ kind: "mfa-choice" });
        if (result.status === "mfa_code") return setStep({ kind: "code" });
        setStep({ kind: "setup", secret: result.secret, qrDataUri: result.qr_data_uri });
    };

    // Confirms the authenticator; the session exists afterwards but the page stays on the codes.
    const confirmSetup = async (code: string) => {
        const result = await confirmMfaSetup(code);
        setStep({ kind: "recovery", me: result.me, codes: result.recovery_codes });
    };

    return (
        <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-slate-50 p-4">
            {step.kind === "password" && (
                <PasswordStep
                    notice={step.notice}
                    returned={step.returned}
                    onResult={onPasswordResult}
                />
            )}
            {step.kind === "new-password" && (
                <NewPasswordStep
                    onResult={onPasswordResult}
                    onRestart={toPassword}
                    onBack={() => toPassword(null)}
                />
            )}
            {step.kind === "mfa-choice" && (
                <MfaChoiceStep
                    onResult={onPasswordResult}
                    onRestart={toPassword}
                    onBack={() => toPassword(null)}
                />
            )}
            {step.kind === "code" && (
                <MfaCodeStep
                    onSignedIn={leave}
                    onRestart={toPassword}
                    onBack={() => toPassword(null)}
                />
            )}
            {step.kind === "setup" && (
                <MfaSetupStep
                    secret={step.secret}
                    qrDataUri={step.qrDataUri}
                    submitLabel="Turn on"
                    backLabel="Back to sign in"
                    confirm={confirmSetup}
                    onRestart={toPassword}
                    onBack={() => toPassword(null)}
                />
            )}
            {step.kind === "recovery" && (
                <RecoveryCodesStep codes={step.codes} onContinue={() => leave(step.me)} />
            )}
        </main>
    );
}
