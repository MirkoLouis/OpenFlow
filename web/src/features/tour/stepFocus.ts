// A user switch remounts the panel, so the wish to focus the step heading must outlive the old one.
let pending = false;

// Asks the next panel (or the current one) to focus its step heading once.
export function requestStepFocus(): void {
    pending = true;
}

// Withdraws the request, for a switch that failed.
export function cancelStepFocus(): void {
    pending = false;
}

// Returns whether focus was requested, and clears the request.
export function consumeStepFocus(): boolean {
    const wasPending = pending;
    pending = false;
    return wasPending;
}
