import type { DemoInfo } from "./demoInfo";
import { PRIMARY_BUTTON, SECONDARY_BUTTON } from "./tourStyles";
import type { TourStep } from "./steps";

interface TourStepViewProps {
    step: TourStep;
    demo: DemoInfo;
    isDone: boolean;
    isWrongUser: boolean;
    isWaiting: boolean;
    isSwitching: boolean;
    currentUserName: string;
    actions: {
        continueAs: () => void;
        takeMeThere: () => void;
        next: () => void;
        back: () => void;
        skip: () => void;
        inboxOpened: () => void;
    };
}

// One step: done first, then "Continue as" for another user, then the step itself.
export function TourStepView({
    step,
    demo,
    isDone,
    isWrongUser,
    isWaiting,
    isSwitching,
    currentUserName,
    actions,
}: TourStepViewProps) {
    const heading = <h2 className="font-semibold text-slate-900">{step.title}</h2>;
    const back = (
        <button type="button" onClick={actions.back} className={SECONDARY_BUTTON}>
            Back
        </button>
    );

    if (isDone) {
        return (
            <div className="space-y-3">
                {heading}
                <p role="status">
                    <span aria-hidden="true">✓ </span>
                    {step.doneText}
                </p>
                <div className="flex flex-wrap gap-2">
                    <button type="button" onClick={actions.next} className={PRIMARY_BUTTON}>
                        Next
                    </button>
                    {back}
                </div>
            </div>
        );
    }

    if (isWrongUser) {
        return (
            <div className="space-y-3">
                {heading}
                <p>
                    This step is done as {step.account.label}. You are signed in as{" "}
                    {currentUserName}.
                </p>
                <div className="flex flex-wrap gap-2">
                    <button
                        type="button"
                        onClick={actions.continueAs}
                        disabled={isSwitching}
                        className={PRIMARY_BUTTON}
                    >
                        Continue as {step.account.label}
                    </button>
                    {back}
                    <button type="button" onClick={actions.skip} className={SECONDARY_BUTTON}>
                        Skip
                    </button>
                </div>
            </div>
        );
    }

    return (
        <div className="space-y-3">
            {heading}
            <p className="text-slate-600">You are: {step.account.label}</p>
            <p>{step.instruction}</p>
            <p className="text-slate-600">
                <span className="font-medium text-slate-700">Why it matters:</span> {step.why}
            </p>
            {step.id === "email" && (
                <a
                    href={demo.inbox_url}
                    target="_blank"
                    rel="noreferrer"
                    onClick={actions.inboxOpened}
                    className="inline-block text-slate-900 underline"
                >
                    Open the inbox
                </a>
            )}
            {isWaiting && <p role="status">Working on it</p>}
            <div className="flex flex-wrap gap-2">
                <button type="button" onClick={actions.takeMeThere} className={PRIMARY_BUTTON}>
                    Take me there
                </button>
                {back}
                <button type="button" onClick={actions.skip} className={SECONDARY_BUTTON}>
                    Skip
                </button>
            </div>
        </div>
    );
}
