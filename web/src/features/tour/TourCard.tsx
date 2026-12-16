import { useState } from "react";
import { useLocation } from "react-router";
import { DevQuickLogin } from "../auth/DevQuickLogin";
import { useSwitchUser } from "../auth/useSwitchUser";
import type { DemoInfo } from "./demoInfo";
import { saveProgress } from "./progress";
import { beginTour, hasUnfinishedProgress } from "./startTour";
import { TourAlert } from "./TourAlert";
import { describeSwitchFailure, readSwitchFailure, type SwitchFailure } from "./switchFailure";
import { TOUR_STEPS } from "./steps";
import { PRIMARY_BUTTON } from "./tourStyles";

interface TourCardProps {
    demo: DemoInfo;
    onPick: (username: string, password: string) => void;
    // True while a password sign-in runs: no second attempt may start.
    disabled?: boolean;
}

// Login-page invitation to the tour, with the sample accounts below it for exploring freely.
export function TourCard({ demo, onPick, disabled = false }: TourCardProps) {
    const switchUser = useSwitchUser();
    // Read once per render; progress only changes when this card is left.
    const label = hasUnfinishedProgress() ? "Continue the tour" : "Start the tour";
    const [isStarting, setIsStarting] = useState(false);
    const location = useLocation();
    // A switch from the panel that failed sends the visitor here with the reason in the state.
    const [failure, setFailure] = useState<SwitchFailure | null>(() =>
        readSwitchFailure(location.state),
    );

    // Signs in as the recruiter and opens the jobs page; a failure stays on the card as a message.
    const start = async () => {
        if (isStarting || disabled) return;
        setIsStarting(true);
        setFailure(null);
        try {
            await beginTour(switchUser, demo.password, saveProgress);
        } catch (error) {
            setFailure(describeSwitchFailure(error, "Recruiter"));
            setIsStarting(false);
        }
    };

    return (
        <>
            <section
                aria-label="Guided tour"
                className="w-full max-w-sm space-y-3 rounded-lg bg-white p-6 shadow"
            >
                <h2 className="text-lg font-semibold text-slate-900">New here? Take the tour</h2>
                <p className="text-sm text-slate-700">
                    Do the work of a hiring team yourself: move applicants, meet a gate, fill in an
                    evaluation and more. About {TOUR_STEPS.length} steps, each one checked as you do
                    it.
                </p>
                {failure && <TourAlert failure={failure} />}
                <button
                    type="button"
                    onClick={() => void start()}
                    disabled={isStarting || disabled}
                    className={`${PRIMARY_BUTTON} w-full py-2`}
                >
                    {label}
                </button>
            </section>
            <DevQuickLogin
                title="Sample accounts"
                password={demo.password}
                onPick={onPick}
                disabled={disabled}
            />
        </>
    );
}
