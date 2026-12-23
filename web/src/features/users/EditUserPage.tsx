import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import { QueryStatus } from "../../components/QueryStatus";
import { useMe } from "../auth/useMe";
import { AccountFields } from "./AccountFields";
import { RoleFields, RolePrivileges } from "./RoleFields";
import { TemporaryPassword } from "./TemporaryPassword";
import { refreshUsers, updateCachedUser } from "./userCache";
import { USER_CHANGED_MESSAGE, USER_MISSING_MESSAGE, type UserFailure } from "./userErrors";
import {
    checkAccount,
    checkRoles,
    formFromUser,
    profileFromForm,
    type FormError,
    type UserFormValues,
} from "./userForm";
import {
    fetchFormOptions,
    fetchUsers,
    FORM_OPTIONS_KEY,
    giveTemporaryPassword,
    setUserActive,
    updateUser,
    USERS_KEY,
    type ManagedUser,
    type UserFormOptions,
} from "./usersApi";
import { UserStepUp } from "./UserStepUp";
import { useStepFocus } from "./useStepFocus";

type Action = "save" | "new-password" | "deactivate" | "reactivate";

interface Notice {
    // "status" for what worked, "alert" for what did not.
    role: "status" | "alert";
    text: string;
}

// What the page shows below its status line.
type View =
    | { kind: "form"; error: FormError | null; notice: Notice | null }
    | { kind: "confirm"; action: Action };

// The form, with what went wrong or what happened.
const formView = (error: FormError | null = null, notice: Notice | null = null): View => ({
    kind: "form",
    error,
    notice,
});
const alertView = (text: string) => formView(null, { role: "alert", text });
const doneView = (text: string) => formView(null, { role: "status", text });

// What the form holds, and the roles the user had when it was filled.
const openForm = (user: ManagedUser) => ({
    values: formFromUser(user),
    openedRoles: user.role_keys,
});

type FormState = ReturnType<typeof openForm>;

// A new temporary password, in component state and nowhere else.
interface Issued {
    username: string;
    password: string;
}

// Title and consequence of each change, shown where the password is asked.
const ACTIONS: Record<Action, { title: (username: string) => string; explanation?: string }> = {
    save: { title: (username) => `Save changes to ${username}` },
    "new-password": {
        title: (username) => `New temporary password for ${username}`,
        explanation: "Signs this user out everywhere. Their current password stops working.",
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

const SECONDARY = "rounded border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700";
const NOTICE = "rounded bg-amber-50 p-2 text-sm text-amber-900";

interface UserFormProps {
    user: ManagedUser;
    options: UserFormOptions;
    values: UserFormValues;
    openedRoles: string[];
    error: FormError | null;
    onChange: (values: UserFormValues) => void;
    onSave: () => void;
}

// Name, username, email address and roles in one form.
function UserForm(props: UserFormProps) {
    const { user, options, values, openedRoles, error } = props;
    // The server refuses every change that keeps a role beyond the caller's own privileges.
    const blocked =
        !user.is_self &&
        options.roles.some((role) => !role.assignable && openedRoles.includes(role.key));

    // Keeps the browser from loading the page again.
    const submit = (event: FormEvent) => {
        event.preventDefault();
        props.onSave();
    };

    return (
        <form onSubmit={submit} noValidate className="space-y-4 rounded-lg bg-white p-6 shadow">
            <AccountFields values={values} error={error} onChange={props.onChange} />
            <RoleFields
                options={options}
                selected={values.roleKeys}
                held={openedRoles}
                own={user.is_self}
                error={error?.field === "roles" ? error.message : null}
                onChange={(roleKeys) => props.onChange({ ...values, roleKeys })}
            />
            <RolePrivileges
                options={options}
                roleKeys={values.roleKeys}
                userName={values.displayName}
            />
            {blocked && (
                <p id="user-save-blocked" className="text-sm text-amber-900">
                    You cannot save: this user has a role you cannot assign.
                </p>
            )}
            <button
                type="submit"
                disabled={blocked}
                aria-describedby={blocked ? "user-save-blocked" : undefined}
                className="rounded bg-slate-900 px-3 py-2 text-white disabled:opacity-60"
            >
                Save changes
            </button>
        </form>
    );
}

interface ActionButtonsProps {
    user: ManagedUser;
    canManage: boolean;
    canDeactivate: boolean;
    onAction: (action: Action) => void;
}

// The changes besides the form, each with the permission of its route.
function ActionButtons({ user, canManage, canDeactivate, onAction }: ActionButtonsProps) {
    // One plain button per change.
    const button = (action: Action, label: string) => (
        <button type="button" onClick={() => onAction(action)} className={SECONDARY}>
            {label}
        </button>
    );

    return (
        <div className="flex flex-wrap gap-2">
            {canManage && button("new-password", "New temporary password")}
            {canDeactivate &&
                (user.is_active
                    ? button("deactivate", "Deactivate")
                    : button("reactivate", "Reactivate"))}
        </div>
    );
}

interface EditUserProps {
    user: ManagedUser;
    // Null for a caller without role.manage, who gets no form.
    options: UserFormOptions | null;
    canDeactivate: boolean;
    // What was typed before a temporary password took the form's place, or null.
    keptForm: FormState | null;
    // The kept form is now this form's own.
    onKeptFormTaken: (none: null) => void;
    // A new temporary password, and the form as it is now.
    onIssued: (issued: Issued, form: FormState) => void;
}

// The form and the actions for one user.
function EditUser(props: EditUserProps) {
    const { user, options, canDeactivate, keptForm, onKeptFormTaken, onIssued } = props;
    const queryClient = useQueryClient();
    // Filled once: a later reload of the list must not overwrite what is being typed.
    const [form, setForm] = useState(() => keptForm ?? openForm(user));
    // Used up, so that a later mount cannot bring back values from before a save. In an effect,
    // because the state above must have read it first.
    useEffect(() => onKeptFormTaken(null), [onKeptFormTaken]);
    const [view, setView] = useState<View>(formView());
    const focusRef = useStepFocus(view);
    const canManage = options !== null;

    // Checks what the browser can, then asks for the password.
    const save = () => {
        const error = checkAccount(form.values) ?? checkRoles(form.values);
        setView(error ? formView(error) : { kind: "confirm", action: "save" });
    };

    // Carries out the change the password was asked for.
    const perform = async (action: Action, password: string): Promise<void> => {
        if (action === "new-password") {
            const temporary = await giveTemporaryPassword(user.id, password);
            refreshUsers(queryClient);
            return onIssued({ username: user.username, password: temporary }, form);
        }
        if (action === "save") {
            const profile = profileFromForm(form.values);
            const saved = await updateUser(user.id, profile, form.openedRoles, password);
            updateCachedUser(queryClient, user.id, saved);
            refreshUsers(queryClient, user.is_self);
            setForm(openForm(saved));
            return setView(doneView("Changes saved."));
        }
        const active = action === "reactivate";
        await setUserActive(user.id, active, password);
        updateCachedUser(queryClient, user.id, { is_active: active });
        refreshUsers(queryClient);
        setView(doneView(active ? "User reactivated." : "User deactivated."));
    };

    // Someone else saved first: their values replace what was typed.
    const reload = async () => {
        void queryClient.invalidateQueries({ queryKey: FORM_OPTIONS_KEY });
        try {
            await queryClient.invalidateQueries({ queryKey: USERS_KEY }, { throwOnError: true });
        } catch {
            return setView(
                alertView("Someone else changed this user. Reload the page before you save."),
            );
        }
        const users = queryClient.getQueryData<ManagedUser[]>(USERS_KEY);
        const current = users?.find((other) => other.id === user.id);
        // A user who has left the list is answered by the gate, not by this form.
        if (current) setForm(openForm(current));
        setView(alertView(USER_CHANGED_MESSAGE));
    };

    // Leads to where the failure can be put right.
    const handleFailure = async (
        action: Action,
        failure: Exclude<UserFailure, { kind: "password" }>,
    ) => {
        if (failure.kind === "changed") return reload();
        if (failure.kind === "form") {
            // The roles may have changed since they were loaded.
            if (failure.error.field === "roles") {
                void queryClient.invalidateQueries({ queryKey: FORM_OPTIONS_KEY });
            }
            // Only saving has fields to point at.
            if (action !== "save") return setView(alertView(failure.error.message));
            return setView(formView(failure.error));
        }
        // A refusal, like a change to oneself, can mean that one's own permissions changed.
        refreshUsers(queryClient, user.is_self || failure.kind === "refused");
        setView(alertView(failure.message));
    };

    // The password form of the change being confirmed.
    const stepUp = (action: Action) => (
        <UserStepUp
            title={ACTIONS[action].title(user.username)}
            explanation={ACTIONS[action].explanation}
            onCancel={() => setView(formView())}
            onSubmit={(password) => perform(action, password)}
            onFailure={(failure) => handleFailure(action, failure)}
            onSessionChanged={() => setView(alertView("Your session changed. Try again."))}
        />
    );

    // The heading, what went wrong, the form and the actions.
    const overview = ({ error, notice }: Extract<View, { kind: "form" }>) => {
        // Why nothing can be changed here, or null.
        const refusal = user.is_self
            ? !canManage && "Someone else has to change your account."
            : !user.can_manage &&
              "This user has privileges that you do not have, so you cannot change them.";
        return (
            <div ref={focusRef} className="space-y-4">
                <Link to="/users" className="text-sm underline">
                    All users
                </Link>
                <h1 tabIndex={-1} className="text-xl font-semibold text-slate-900 outline-none">
                    Edit {user.username}
                </h1>
                {notice?.role === "alert" && (
                    <p role="alert" className={NOTICE}>
                        {notice.text}
                    </p>
                )}
                {!user.is_active && <p className="text-sm text-slate-500">Inactive</p>}
                {refusal ? (
                    <p className="text-slate-500">{refusal}</p>
                ) : (
                    <>
                        {options ? (
                            <UserForm
                                user={user}
                                options={options}
                                values={form.values}
                                openedRoles={form.openedRoles}
                                error={error}
                                onChange={(values) => setForm({ ...form, values })}
                                onSave={save}
                            />
                        ) : (
                            <p className="text-slate-700">{user.display_name}</p>
                        )}
                        {/* The server refuses these on one's own account. */}
                        {!user.is_self && (
                            <ActionButtons
                                user={user}
                                canManage={canManage}
                                canDeactivate={canDeactivate}
                                onAction={(action) => setView({ kind: "confirm", action })}
                            />
                        )}
                    </>
                )}
            </div>
        );
    };

    // Successes only: an alert announces itself where it is shown.
    const done = view.kind === "form" && view.notice?.role === "status" ? view.notice.text : null;
    return (
        <div className="max-w-xl space-y-4">
            {/* Stays mounted, so that screen readers announce the words put into it. */}
            <p role="status" className={done ? NOTICE : "sr-only"}>
                {done}
            </p>
            {view.kind === "confirm" ? stepUp(view.action) : overview(view)}
        </div>
    );
}

// The temporary password once there is one, else what one user's page needs. Nothing is
// requested for someone who may change nobody.
function EditUserGate({ userId }: { userId: string }) {
    const [issued, setIssued] = useState<Issued | null>(null);
    const [keptForm, setKeptForm] = useState<FormState | null>(null);
    // Set by the first load that works; a later one that fails leaves the form open.
    const [opened, setOpened] = useState(false);
    const meQuery = useMe();
    const permissions = meQuery.data?.permissions;
    const canView = Boolean(permissions?.["user.view"]);
    const canManage = Boolean(permissions?.["role.manage"]);
    const canDeactivate = Boolean(permissions?.["user.deactivate"]);
    const enabled = canView && (canManage || canDeactivate);
    // There is no route for one user; the form opens with a list loaded just now.
    const users = useQuery({
        queryKey: USERS_KEY,
        queryFn: fetchUsers,
        enabled,
        refetchOnMount: "always",
    });
    const options = useQuery({
        queryKey: FORM_OPTIONS_KEY,
        queryFn: fetchFormOptions,
        enabled: enabled && canManage,
    });
    if (!opened && users.isFetchedAfterMount && users.isSuccess) setOpened(true);

    // Above every gate: nothing loaded in the background takes the password away.
    if (issued) {
        return (
            <TemporaryPassword username={issued.username} password={issued.password}>
                <button type="button" onClick={() => setIssued(null)} className={SECONDARY}>
                    Done
                </button>
            </TemporaryPassword>
        );
    }
    if (!permissions) return <QueryStatus query={meQuery} what="your account" />;
    if (!canView) {
        return <p className="text-slate-500">You do not have permission to view users.</p>;
    }
    if (!enabled) {
        return <p className="text-slate-500">You do not have permission to change users.</p>;
    }
    // A failed load at opening offers Retry rather than a form filled with old data.
    if (!opened || !users.data) {
        const loading = users.isPending || !users.isFetchedAfterMount;
        return <QueryStatus query={{ ...users, isPending: loading }} what="users" />;
    }
    const user = users.data.find((other) => other.id === userId);
    if (!user) return <p className="text-slate-500">{USER_MISSING_MESSAGE}</p>;
    // With role.manage the whole page waits for the roles; without it there is no form.
    if (canManage && !options.data) {
        return <QueryStatus query={options} what="roles and permissions" />;
    }
    return (
        <EditUser
            user={user}
            options={canManage ? (options.data ?? null) : null}
            canDeactivate={canDeactivate}
            keptForm={keptForm}
            onKeptFormTaken={setKeptForm}
            onIssued={(password, form) => {
                setKeptForm(form);
                setIssued(password);
            }}
        />
    );
}

// Edit user: keyed by who is signed in and whose page it is, so nothing typed or shown for
// one carries over to another.
export function EditUserPage() {
    const { userId = "" } = useParams();
    const meQuery = useMe();
    return <EditUserGate key={`${meQuery.data?.user.id}/${userId}`} userId={userId} />;
}
