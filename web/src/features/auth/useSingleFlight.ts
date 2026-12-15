import { useCallback, useRef, useState } from "react";

// Runs one task at a time: a second call while one is running (a double click, Enter twice) is
// ignored. A task that returns true has finished the step for good, so the lock stays on and the
// button stays disabled while the page moves on.
export function useSingleFlight() {
    const running = useRef(false);
    const [pending, setPending] = useState(false);

    // Starts the task unless one is already running.
    const run = useCallback(async (task: () => Promise<boolean | void>): Promise<void> => {
        if (running.current) return;
        running.current = true;
        setPending(true);
        let finished: boolean | void = false;
        try {
            finished = await task();
        } finally {
            // Release the lock unless the step is done, also when the task threw.
            if (finished !== true) {
                running.current = false;
                setPending(false);
            }
        }
    }, []);

    return { pending, run };
}
