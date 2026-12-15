import { useEffect, useRef, useState } from "react";
import { downloadTextFile } from "../../lib/downloadTextFile";

interface RecoveryCodesStepProps {
    codes: string[];
    onContinue: () => void;
}

const SECONDARY = "rounded border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700";

// Copy needs a secure context; on plain HTTP navigator.clipboard is undefined.
function canCopy(): boolean {
    return typeof navigator !== "undefined" && typeof navigator.clipboard?.writeText === "function";
}

// Shown once after setup: the recovery codes, to copy or download, then Continue.
export function RecoveryCodesStep({ codes, onContinue }: RecoveryCodesStepProps) {
    const headingRef = useRef<HTMLHeadingElement>(null);
    const [saved, setSaved] = useState(false);
    const [copyResult, setCopyResult] = useState<string | null>(null);

    // Tells screen reader users the step changed; idempotent under Strict Mode.
    useEffect(() => {
        headingRef.current?.focus();
    }, []);

    // Copies all codes, one per line; a refusal is reported, never thrown.
    const copy = async () => {
        try {
            await navigator.clipboard.writeText(codes.join("\n"));
            setCopyResult("Copied");
        } catch {
            setCopyResult("Could not copy. Select the codes and copy them.");
        }
    };

    // Saves the codes as a plain text file; it holds no password or secret.
    const download = () => {
        downloadTextFile(
            "openflow-recovery-codes.txt",
            ["OpenFlow recovery codes", ...codes].join("\n") + "\n",
        );
    };

    return (
        <section className="w-full max-w-sm space-y-4 rounded-lg bg-white p-6 shadow">
            <h1
                ref={headingRef}
                tabIndex={-1}
                className="text-xl font-semibold text-slate-900 outline-none"
            >
                Save your recovery codes
            </h1>
            <p className="text-sm text-slate-700">
                Each works once, if you lose your phone. They are not shown again.
            </p>
            <ul className="grid grid-cols-1 gap-1 font-mono text-sm text-slate-900">
                {/* One line per code. */}
                {codes.map((code) => (
                    <li key={code}>{code}</li>
                ))}
            </ul>
            <div className="flex items-center gap-2">
                {canCopy() && (
                    <button type="button" onClick={() => void copy()} className={SECONDARY}>
                        Copy
                    </button>
                )}
                <button type="button" onClick={download} className={SECONDARY}>
                    Download
                </button>
                <span role="status" className="text-sm text-slate-700">
                    {copyResult}
                </span>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-700">
                <input
                    type="checkbox"
                    checked={saved}
                    onChange={(event) => setSaved(event.target.checked)}
                />
                I saved these codes
            </label>
            <button
                type="button"
                disabled={!saved}
                onClick={onContinue}
                className="w-full rounded bg-slate-900 px-3 py-2 text-white disabled:opacity-60"
            >
                Continue
            </button>
        </section>
    );
}
