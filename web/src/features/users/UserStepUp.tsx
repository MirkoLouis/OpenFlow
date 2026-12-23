import { useQueryClient } from "@tanstack/react-query";
import type { ComponentProps } from "react";
import { StepUpForm } from "../account/StepUpForm";
import { recheckSession } from "../auth/useMe";
import { describeUserError, type UserFailure } from "./userErrors";

type ShownProps = Pick<
    ComponentProps<typeof StepUpForm>,
    "title" | "explanation" | "submitLabel" | "cancelLabel" | "children" | "onCancel"
>;

interface UserStepUpProps extends ShownProps {
    // Carries out the change; resolves when the page has moved on.
    onSubmit: (password: string) => Promise<void>;
    // A failure that leads away from the password.
    onFailure: (failure: Exclude<UserFailure, { kind: "password" }>) => void | Promise<void>;
    // The session's token was replaced, but someone is still signed in.
    onSessionChanged: () => void;
}

// The admin's own password before a change to a user; no code is asked for.
export function UserStepUp({ onSubmit, onFailure, onSessionChanged, ...shown }: UserStepUpProps) {
    const queryClient = useQueryClient();

    // Sends the change and passes on what the password form cannot answer.
    const submit = async (password: string) => {
        try {
            await onSubmit(password);
        } catch (error) {
            const failure = describeUserError(error);
            // Thrown on, so that the password form shows it.
            if (failure.kind === "password") throw error;
            await onFailure(failure);
        }
    };

    return (
        <StepUpForm
            {...shown}
            needsCode={false}
            onSubmit={({ password }) => submit(password)}
            onOutdated={async () => onSessionChanged()}
            onSignedOut={async () => {
                // With nobody signed in any more, the app itself leads to the sign-in page.
                if (await recheckSession(queryClient)) onSessionChanged();
            }}
        />
    );
}
