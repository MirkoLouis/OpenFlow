import { useState } from "react";
import { ERROR_CODES, errorMessage, gateFailureReasons, hasErrorCode } from "../../lib/apiErrors";
import { useMe } from "../auth/useMe";
import {
    useMoveApplication,
    useRefreshApplication,
    type AllowedMove,
    type ApplicationDetail,
} from "./queries";

// A move waiting for the user's reason; override marks a gate override.
interface ReasonPrompt {
    move: AllowedMove;
    override: boolean;
}

// Buttons for the API's allowed moves, with a reason prompt and inline API errors.
export function MoveButtons({ application }: { application: ApplicationDetail }) {
    const { data: me } = useMe();
    const move = useMoveApplication(application);
    const refresh = useRefreshApplication(application);
    const [prompt, setPrompt] = useState<ReasonPrompt | null>(null);
    const [reason, setReason] = useState("");
    // The move the last request tried, so a failed gate can be retried as an override.
    const [attempted, setAttempted] = useState<AllowedMove | null>(null);

    const canOverride = Boolean(me?.permissions["application.override_gate"]);

    // Sends the move; on success the prompt closes and the data refreshes.
    function sendMove(target: AllowedMove, override: boolean, moveReason: string) {
        setAttempted(target);
        move.mutate(
            {
                to_stage: target.to_stage,
                ...(moveReason.trim() !== "" && { reason: moveReason.trim() }),
                ...(override && { override_gate: true }),
            },
            {
                onSuccess: () => {
                    setPrompt(null);
                    setReason("");
                },
            },
        );
    }

    // A click on a move: ask for a reason when required, otherwise send right away.
    function chooseMove(target: AllowedMove) {
        move.reset();
        if (!target.requires_reason) {
            sendMove(target, false, "");
            return;
        }
        setReason("");
        setPrompt({ move: target, override: false });
    }

    // Reloads the latest data after a version conflict and clears the error.
    async function reload() {
        await refresh();
        move.reset();
    }

    // Empty state: no next steps for this user or stage.
    if (application.allowed_moves.length === 0) {
        return <p className="text-sm text-slate-500">No moves available.</p>;
    }

    const reasons = gateFailureReasons(move.error);
    const needsReason = prompt !== null;

    return (
        <div className="space-y-3">
            <div className="flex flex-wrap gap-2">
                {application.allowed_moves.map((allowed) => (
                    <button
                        key={allowed.to_stage}
                        type="button"
                        disabled={move.isPending}
                        onClick={() => chooseMove(allowed)}
                        title={
                            allowed.gate_ok === false
                                ? "The gate for this move is not met"
                                : undefined
                        }
                        className="rounded border border-slate-300 bg-white px-3 py-1.5 hover:bg-slate-50 disabled:opacity-60"
                    >
                        {allowed.name}
                    </button>
                ))}
            </div>

            {prompt && (
                <div className="space-y-2">
                    <label
                        htmlFor="move-reason"
                        className="block text-sm font-medium text-slate-700"
                    >
                        Reason
                    </label>
                    <textarea
                        id="move-reason"
                        rows={2}
                        value={reason}
                        onChange={(event) => setReason(event.target.value)}
                        className="w-full rounded border border-slate-300 px-3 py-2"
                    />
                    <div className="flex gap-2">
                        <button
                            type="button"
                            disabled={move.isPending || reason.trim() === ""}
                            onClick={() => sendMove(prompt.move, prompt.override, reason)}
                            className="rounded bg-slate-900 px-3 py-1.5 text-white disabled:opacity-60"
                        >
                            Confirm move
                        </button>
                        <button
                            type="button"
                            onClick={() => setPrompt(null)}
                            className="rounded border border-slate-300 px-3 py-1.5"
                        >
                            Cancel
                        </button>
                    </div>
                </div>
            )}

            {hasErrorCode(move.error, ERROR_CODES.moveVersionConflict) && (
                <div role="alert" className="rounded bg-amber-50 p-3 text-sm text-amber-900">
                    <p>Someone else moved this applicant. Reload to see the latest.</p>
                    <button
                        type="button"
                        onClick={() => void reload()}
                        className="mt-2 rounded border border-amber-700 px-3 py-1"
                    >
                        Reload
                    </button>
                </div>
            )}

            {hasErrorCode(move.error, ERROR_CODES.moveGateFailed) && (
                <div role="alert" className="rounded bg-red-50 p-3 text-sm text-red-800">
                    <p>This move is blocked by the stage gate:</p>
                    <ul className="list-disc pl-5">
                        {reasons.map((gateReason, index) => (
                            // Index key: reasons can repeat, so the text is not unique.
                            <li key={index}>{gateReason}</li>
                        ))}
                    </ul>
                    {canOverride && attempted && !needsReason && (
                        <button
                            type="button"
                            onClick={() => {
                                setReason("");
                                setPrompt({ move: attempted, override: true });
                            }}
                            className="mt-2 rounded border border-red-700 px-3 py-1"
                        >
                            Override with reason
                        </button>
                    )}
                </div>
            )}

            {move.isError &&
                !hasErrorCode(move.error, ERROR_CODES.moveVersionConflict) &&
                !hasErrorCode(move.error, ERROR_CODES.moveGateFailed) && (
                    <p role="alert" className="rounded bg-red-50 p-2 text-sm text-red-700">
                        {errorMessage(
                            move.error,
                            "Could not move the applicant. Please try again.",
                        )}
                    </p>
                )}
        </div>
    );
}
