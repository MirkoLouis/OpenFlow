import { ApiError } from "../../lib/apiClient";
import { SampleDataMissingError } from "./sampleData";

// What to tell the visitor when signing in for the tour failed.
export interface SwitchFailure {
    message: string;
    showReset: boolean; // whether the reset command helps
}

// Turns any error of a switch (login, finding the sample data) into a message; never throws.
export function describeSwitchFailure(error: unknown, accountLabel: string): SwitchFailure {
    if (error instanceof SampleDataMissingError) {
        return { message: "The sample data is missing or out of date.", showReset: true };
    }
    const couldNot = `Could not sign in as ${accountLabel}.`;
    if (error instanceof ApiError && error.status === 429) {
        return { message: `${couldNot} Too many attempts: try again later.`, showReset: false };
    }
    if (error instanceof ApiError && error.status === 0) {
        return { message: `${couldNot} The server did not answer.`, showReset: false };
    }
    if (error instanceof ApiError) {
        return { message: `${couldNot} The sample data may be out of date.`, showReset: true };
    }
    return {
        message: `Something went wrong while signing in as ${accountLabel}.`,
        showReset: false,
    };
}
