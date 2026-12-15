import { TOUR_STEPS } from "./steps";

interface TourStepListProps {
    current: number;
    done: readonly string[];
    onPick: (index: number) => void;
}

// Every step as a button, so the visitor can open any of them.
export function TourStepList({ current, done, onPick }: TourStepListProps) {
    return (
        <ol aria-label="All steps" className="mt-2 space-y-1">
            {/* One row per step. */}
            {TOUR_STEPS.map((step, index) => (
                <li key={step.id}>
                    <button
                        type="button"
                        onClick={() => onPick(index)}
                        aria-current={index === current ? "step" : undefined}
                        className={`w-full rounded px-2 py-1 text-left hover:bg-slate-100 ${
                            index === current ? "bg-slate-100 font-medium" : ""
                        }`}
                    >
                        {index + 1}. {step.title}
                        {done.includes(step.id) && <span> (done)</span>}
                    </button>
                </li>
            ))}
        </ol>
    );
}
