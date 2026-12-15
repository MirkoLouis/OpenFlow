import { ApiError } from "../../lib/apiClient";
import { z } from "zod";
import { SecondFactorNeededError, SessionLostError } from "../auth/useSwitchUser";
import { SampleDataMissingError } from "./sampleData";

// What to tell the visitor when signing in for the tour failed.
export interface SwitchFailure {
    message: string;
    showReset: boolean; // whether the reset command helps
}

// Key under which a failure travels in the route state to the login page.
export const SWITCH_FAILURE_STATE_KEY = "tourFailure";

const switchFailureSchema = z.object({ message: z.string(), showReset: z.boolean() });

// Reads a failure from route state, which is untyped; null when absent or of another shape.
export function readSwitchFailure(state: unknown): SwitchFailure | null {
    if (typeof state !== "object" || state === null) return null;
    const parsed = switchFailureSchema.safeParse(
        (state as Record<string, unknown>)[SWITCH_FAILURE_STATE_KEY],
    );
    return parsed.success ? parsed.data : null;
}

// Turns any error of a switch (login, finding the sample data) into a message; never throws.
export function describeSwitchFailure(caught: unknown, accountLabel: string): SwitchFailure {
    // A lost session wraps the real error.
    const error = caught instanceof SessionLostError ? caught.cause : caught;
    if (error instanceof SampleDataMissingError) {
        return { message: "The sample data is missing or out of date.", showReset: true };
    }
    if (error instanceof SecondFactorNeededError) {
        return {
            message:
                "This account asks for a code from an authenticator app, so the tour cannot sign in to it. Resetting the sample data removes that.",
            showReset: true,
        };
    }
    const couldNot = `Could not sign in as ${accountLabel}.`;
    if (error instanceof ApiError && error.status === 429) {
        return { message: `${couldNot} Too many attempts: try again later.`, showReset: false };
    }
    if (error instanceof ApiError && error.status === 0) {
        return { message: `${couldNot} The server did not answer.`, showReset: false };
    }
    // An API error that is not wrapped came from the first logout, so nothing is known about who
    // is signed in: say only that the switch failed.
    if (error instanceof ApiError && !(caught instanceof SessionLostError)) {
        return {
            message: `Switching to ${accountLabel} did not work. Try again.`,
            showReset: false,
        };
    }
    if (error instanceof ApiError) {
        return { message: `${couldNot} The sample data may be out of date.`, showReset: true };
    }
    return {
        message: `Something went wrong while signing in as ${accountLabel}.`,
        showReset: false,
    };
}
