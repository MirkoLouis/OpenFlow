import { RESET_COMMANDS } from "./sampleData";
import type { SwitchFailure } from "./switchFailure";

// The reset steps as one sentence, shared by every message that points at them.
export function ResetHint() {
    return (
        <span>
            To start from fresh sample data, stop the demo with Ctrl-C, run{" "}
            <code className="rounded bg-slate-100 px-1">{RESET_COMMANDS[0]}</code>, then{" "}
            <code className="rounded bg-slate-100 px-1">{RESET_COMMANDS[1]}</code>.
        </span>
    );
}

// An error line for the tour; announced at once because it has role alert.
export function TourAlert({ failure }: { failure: SwitchFailure }) {
    return (
        <p role="alert" className="rounded bg-red-50 p-2 text-sm text-red-700">
            {failure.message} {failure.showReset && <ResetHint />}
        </p>
    );
}
