import { useEffect, useRef } from "react";

// Whenever step changes, moves the focus inside the returned element: to what has an error,
// else to the heading. An effect of the parent runs after those of its children, so this wins.
export function useStepFocus(step: object) {
    const ref = useRef<HTMLDivElement>(null);
    useEffect(() => {
        const root = ref.current;
        const target = root?.querySelector<HTMLElement>("[data-error]");
        (target ?? root?.querySelector<HTMLElement>("h1"))?.focus();
    }, [step]);
    return ref;
}
