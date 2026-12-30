import type { ManagedUser } from "./usersApi";

export type UserAction = "save" | "new-password" | "reset-mfa" | "deactivate" | "reactivate";

// Title and consequence of each change, shown where the password is asked.
export const ACTIONS: Record<
    UserAction,
    { title: (username: string) => string; explanation?: string }
> = {
    save: { title: (username) => `Save changes to ${username}` },
    "new-password": {
        title: (username) => `New temporary password for ${username}`,
        explanation: "Signs this user out everywhere. Their current password stops working.",
    },
    "reset-mfa": {
        title: (username) => `Reset MFA for ${username}`,
        explanation:
            "Removes their authenticator and recovery codes and signs them out everywhere. If they need MFA, they set it up at the next sign-in.",
    },
    deactivate: {
        title: (username) => `Deactivate ${username}`,
        explanation: "This user is signed out and cannot sign in until you reactivate them.",
    },
    reactivate: {
        title: (username) => `Reactivate ${username}`,
        explanation: "This user can sign in again.",
    },
};

interface ActionButtonsProps {
    user: ManagedUser;
    canManage: boolean;
    canDeactivate: boolean;
    onAction: (action: UserAction) => void;
}

// The changes besides the form, each with the permission of its route.
export function ActionButtons({ user, canManage, canDeactivate, onAction }: ActionButtonsProps) {
    // One plain button per change.
    const button = (action: UserAction, label: string) => (
        <button
            type="button"
            onClick={() => onAction(action)}
            className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700"
        >
            {label}
        </button>
    );

    return (
        <div className="flex flex-wrap gap-2">
            {canManage && button("new-password", "New temporary password")}
            {canManage && user.mfa === "on" && button("reset-mfa", "Reset MFA")}
            {canDeactivate &&
                (user.is_active
                    ? button("deactivate", "Deactivate")
                    : button("reactivate", "Reactivate"))}
        </div>
    );
}
