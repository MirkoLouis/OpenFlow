import { useEffect, useRef, useState } from "react";
import type { DemoInfo } from "./demoInfo";
import { TourAlert } from "./TourAlert";
import { TourClosing } from "./TourClosing";
import { TourStepList } from "./TourStepList";
import { TourStepView } from "./TourStepView";
import { PRIMARY_BUTTON, SECONDARY_BUTTON } from "./tourStyles";
import { TOUR_STEPS } from "./steps";
import { consumeStepFocus } from "./stepFocus";
import { useTour } from "./useTour";

// Docked at the left of the shell on wide screens and above the content on narrow ones.
const PANEL_CLASSES =
    "w-full border-b border-slate-200 bg-white p-4 text-sm text-slate-700 lg:w-80 lg:shrink-0 lg:border-b-0 lg:border-r lg:self-start lg:sticky lg:top-0 lg:max-h-screen lg:overflow-y-auto";

// The guided tour: the current step, its checks and the controls to move through the steps.
export function TourPanel({ demo }: { demo: DemoInfo }) {
    const tour = useTour(demo);
    const [showAllSteps, setShowAllSteps] = useState(false);
    const { progress, actions } = tour;
    const sectionRef = useRef<HTMLElement>(null);

    // After a step change or a user switch the clicked button is gone, so the heading takes focus.
    // A request made before this panel mounted counts too; a plain page load makes none.
    const { focusToken } = tour;
    useEffect(() => {
        const requested = consumeStepFocus();
        if (!requested && focusToken === 0) return;
        sectionRef.current?.querySelector<HTMLElement>("h2")?.focus();
    }, [focusToken]);

    // Before the first start: one line.
    if (!progress) {
        return (
            <section ref={sectionRef} aria-label="Guided tour" className={PANEL_CLASSES}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium text-slate-900">
                        Learn OpenFlow with a guided tour
                    </span>
                    <button
                        type="button"
                        onClick={actions.start}
                        disabled={tour.isSwitching}
                        className={PRIMARY_BUTTON}
                    >
                        Start the tour
                    </button>
                </div>
                {tour.failure && (
                    <div className="mt-2">
                        <TourAlert failure={tour.failure} />
                    </div>
                )}
            </section>
        );
    }

    const onClosingPage = progress.current >= TOUR_STEPS.length;
    const counter = onClosingPage
        ? "Tour · finished"
        : `Tour · ${tour.stepNumber} of ${TOUR_STEPS.length}`;

    return (
        <section ref={sectionRef} aria-label="Guided tour" className={PANEL_CLASSES}>
            <div className="flex items-center justify-between gap-2">
                <p className="font-medium text-slate-900">{counter}</p>
                <div className="flex gap-2">
                    {!progress.collapsed && (
                        <button
                            type="button"
                            onClick={() => setShowAllSteps((shown) => !shown)}
                            aria-expanded={showAllSteps}
                            className={SECONDARY_BUTTON}
                        >
                            All steps
                        </button>
                    )}
                    <button
                        type="button"
                        onClick={() => actions.setCollapsed(!progress.collapsed)}
                        className={SECONDARY_BUTTON}
                    >
                        {progress.collapsed ? "Reopen" : "Collapse"}
                    </button>
                </div>
            </div>
            {!progress.collapsed && (
                <div className="mt-3 space-y-3">
                    {showAllSteps && (
                        <TourStepList
                            current={progress.current}
                            done={progress.done}
                            onPick={(index) => {
                                actions.goTo(index);
                                setShowAllSteps(false);
                            }}
                        />
                    )}
                    {tour.failure && <TourAlert failure={tour.failure} />}
                    {tour.wasReset ? (
                        <div className="space-y-3">
                            <p role="status">
                                The sample data was reset, so this tour no longer matches it.
                            </p>
                            <button
                                type="button"
                                onClick={actions.start}
                                disabled={tour.isSwitching}
                                className={PRIMARY_BUTTON}
                            >
                                Start again
                            </button>
                        </div>
                    ) : onClosingPage || !tour.step ? (
                        <TourClosing
                            onBack={actions.back}
                            onExplore={() => actions.setCollapsed(true)}
                        />
                    ) : (
                        <TourStepView
                            step={tour.step}
                            demo={demo}
                            isDone={tour.isStepDone}
                            isWrongUser={tour.isWrongUser}
                            isWaiting={tour.isWaiting}
                            isSwitching={tour.isSwitching}
                            currentUserName={tour.currentUserName}
                            actions={actions}
                        />
                    )}
                </div>
            )}
        </section>
    );
}
