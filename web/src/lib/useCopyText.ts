import { useState } from "react";

// Copy needs a secure context; on plain HTTP navigator.clipboard is undefined.
function canCopy(): boolean {
    return typeof navigator !== "undefined" && typeof navigator.clipboard?.writeText === "function";
}

// Copies text to the clipboard; a refusal is reported with failureMessage, never thrown.
export function useCopyText(failureMessage: string) {
    const [result, setResult] = useState<string | null>(null);

    // Writes the text and says how it went.
    const copy = async (text: string) => {
        try {
            await navigator.clipboard.writeText(text);
            setResult("Copied");
        } catch {
            setResult(failureMessage);
        }
    };

    return { available: canCopy(), result, copy };
}
