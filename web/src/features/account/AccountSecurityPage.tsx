import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { QueryStatus, hasNoData } from "../../components/QueryStatus";
import { ERROR_CODES, hasErrorCode } from "../../lib/apiErrors";
import { ME_QUERY_KEY } from "../auth/authApi";
import { MfaSetupStep } from "../auth/MfaSetupStep";
import { RecoveryCodesStep } from "../auth/RecoveryCodesStep";
import {
    confirmEnrollment,
    createRecoveryCodes,
    fetchMfaStatus,
    MFA_STATUS_KEY,
    startEnrollment,
    turnOff,
    type Enrollment,
    type MfaStatus,
    type StepUp,
} from "./accountApi";
import { StepUpForm } from "./StepUpForm";

type Action = "turn-on" | "replace" | "recovery-codes" | "turn-off";

// What the page shows. Component state only: leaving the page forgets the key and the codes.
type Step =
    | { kind: "overview"; notice: string | null }
    | { kind: "step-up"; action: Action }
    | { kind: "setup"; enrollment: Enrollment; replaces: boolean }
    | { kind: "recovery"; codes: string[] };

const OVERVIEW: Step = { kind: "overview", notice: null };
// At this many recovery codes or fewer the page suggests new ones.
const FEW_CODES = 3;

// Heading and consequence of each change, shown where the password is asked.
const ACTIONS: Record<Action, { title: string; explanation?: string }> = {
    "turn-on": { title: "Turn on multi-factor sign-in" },
    replace: {
        title: "Replace your authenticator",
        explanation:
            "Your current authenticator works until the new one is set up. You also get new recovery codes.",
    },
    "recovery-codes": {
        title: "Create new recovery codes",
        explanation: "Your old recovery codes stop working.",
    },
    "turn-off": {
        title: "Turn off multi-factor sign-in",
        explanation: "You will sign in with your password only.",
    },
};

// Where every user manages their own multi-factor sign-in.
export function AccountSecurityPage() {
    const queryClient = useQueryClient();
    const [step, setStep] = useState<Step>(OVERVIEW);
    // Always asked again on opening: another device may have changed it.
    const status = useQuery({
        queryKey: MFA_STATUS_KEY,
        queryFn: fetchMfaStatus,
        refetchOnMount: "always",
    });
    const reloadStatus = () => queryClient.invalidateQueries({ queryKey: MFA_STATUS_KEY });

    // Shows fresh recovery codes while the overview behind them catches up.
    const showCodes = (codes: string[]) => {
        setStep({ kind: "recovery", codes });
        void reloadStatus();
    };

    // Carries out the change that the password (and code) were asked for.
    const perform = async (action: Action, stepUp: StepUp): Promise<void> => {
        if (action === "recovery-codes") return showCodes(await createRecoveryCodes(stepUp));
        if (action === "turn-off") {
            await turnOff(stepUp);
            await reloadStatus();
            return setStep(OVERVIEW);
        }
        const enrollment = await startEnrollment(stepUp);
        setStep({ kind: "setup", enrollment, replaces: action === "replace" });
    };

    // Returns to an overview that no longer matched the server.
    const showOutdated = async () => {
        await reloadStatus();
        setStep({ kind: "overview", notice: "Your sign-in settings have changed." });
    };

    // This session's token is no longer valid. If nobody is signed in now, the shell leads to the
    // sign-in page; otherwise another tab made a change, and the cookie already has its new token.
    const handleSignedOut = async () => {
        await queryClient.invalidateQueries({ queryKey: ME_QUERY_KEY });
        if (queryClient.getQueryData(ME_QUERY_KEY)) await showOutdated();
    };

    // Confirms the new authenticator; CodeForm shows every other failure itself.
    const confirmSetup = async (code: string) => {
        try {
            showCodes(await confirmEnrollment(code));
        } catch (error) {
            if (!hasErrorCode(error, ERROR_CODES.authNotAuthenticated)) throw error;
            await handleSignedOut();
        }
    };

    if (step.kind === "step-up") {
        return (
            <StepUpForm
                {...ACTIONS[step.action]}
                needsCode={step.action !== "turn-on"}
                onSubmit={(stepUp) => perform(step.action, stepUp)}
                onCancel={() => setStep(OVERVIEW)}
                onOutdated={showOutdated}
                onSignedOut={handleSignedOut}
            />
        );
    }
    if (step.kind === "setup") {
        return (
            <MfaSetupStep
                secret={step.enrollment.secret}
                qrDataUri={step.enrollment.qr_data_uri}
                submitLabel={step.replaces ? "Replace" : "Turn on"}
                backLabel="Cancel"
                confirm={confirmSetup}
                onRestart={(notice) => setStep({ kind: "overview", notice })}
                onBack={() => setStep(OVERVIEW)}
            />
        );
    }
    if (step.kind === "recovery") {
        return <RecoveryCodesStep codes={step.codes} onContinue={() => setStep(OVERVIEW)} />;
    }
    return (
        <section className="max-w-xl space-y-4">
            <h1 className="text-xl font-semibold text-slate-900">Account security</h1>
            {step.notice && (
                <p role="status" className="rounded bg-amber-50 p-2 text-sm text-amber-900">
                    {step.notice}
                </p>
            )}
            {hasNoData(status) || !status.data ? (
                <QueryStatus query={status} what="your security settings" />
            ) : (
                <MfaOverview
                    status={status.data}
                    onAction={(action) => setStep({ kind: "step-up", action })}
                />
            )}
        </section>
    );
}

interface MfaOverviewProps {
    status: MfaStatus;
    onAction: (action: Action) => void;
}

// The state of the user's multi-factor sign-in and the changes it allows.
function MfaOverview({ status, onAction }: MfaOverviewProps) {
    const left = status.recovery_codes_left;

    // One plain button per change.
    const button = (action: Action, label: string) => (
        <button
            type="button"
            onClick={() => onAction(action)}
            className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700"
        >
            {label}
        </button>
    );

    if (!status.enabled) {
        return (
            <div className="space-y-3 rounded-lg bg-white p-6 shadow">
                <p className="font-medium text-slate-900">Multi-factor sign-in: off</p>
                <p className="text-sm text-slate-700">
                    Sign in with your password and a code from your phone.
                </p>
                {button("turn-on", "Turn on")}
            </div>
        );
    }
    return (
        <div className="space-y-3 rounded-lg bg-white p-6 shadow">
            <p className="font-medium text-slate-900">Multi-factor sign-in: on</p>
            <p className="text-sm text-slate-700">
                {`${left} recovery ${left === 1 ? "code" : "codes"} left`}
            </p>
            {left <= FEW_CODES && (
                <p className="text-sm text-amber-900">Create new ones before you run out.</p>
            )}
            <div className="flex flex-wrap gap-2">
                {button("replace", "Replace authenticator")}
                {button("recovery-codes", "New recovery codes")}
                {!status.required && button("turn-off", "Turn off")}
            </div>
            {status.required && (
                <p className="text-sm text-slate-700">
                    Your role needs this, so it can&apos;t be turned off.
                </p>
            )}
        </div>
    );
}
