import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { QueryStatus } from "../../components/QueryStatus";
import { useMe } from "../auth/useMe";
import { AccountFields } from "./AccountFields";
import { MfaFields, mfaPolicyText } from "./MfaFields";
import { RoleFields, RolePrivileges, roleNames } from "./RoleFields";
import { TemporaryPassword } from "./TemporaryPassword";
import { refreshUsers } from "./userCache";
import type { UserFailure } from "./userErrors";
import {
    EMPTY_FORM,
    checkAccount,
    checkRoles,
    profileFromForm,
    type FormError,
    type UserFormValues,
} from "./userForm";
import { createUser, fetchFormOptions, FORM_OPTIONS_KEY, type UserFormOptions } from "./usersApi";
import { UserStepUp } from "./UserStepUp";
import { useStepFocus } from "./useStepFocus";

const STEPS = ["Account", "Setup", "Confirm"] as const;

type Step = (typeof STEPS)[number];

// What the form shows.
type View =
    { kind: "step"; step: Step; error: FormError | null } | { kind: "message"; text: string };

// A new user's temporary password, in component state and nowhere else.
interface Issued {
    username: string;
    password: string;
}

// A step, with the error that led there if there is one.
const atStep = (step: Step, error: FormError | null = null): View => ({
    kind: "step",
    step,
    error,
});

const PRIMARY = "rounded bg-slate-900 px-3 py-2 text-white";
const SECONDARY = "rounded border border-slate-300 px-3 py-2 text-slate-700";

// The names of the three steps with the current one marked.
function StepList({ current }: { current: Step }) {
    return (
        <ol aria-label="Steps" className="flex gap-4 text-sm text-slate-500">
            {STEPS.map((step, index) => (
                <li
                    key={step}
                    aria-current={step === current ? "step" : undefined}
                    className={step === current ? "font-semibold text-slate-900" : undefined}
                >
                    {index + 1} {step}
                </li>
            ))}
        </ol>
    );
}

interface StepFormProps {
    title: string;
    onNext: () => void;
    // The way back: a link or a button.
    back: ReactNode;
    children: ReactNode;
}

// The card of steps 1 and 2; Enter goes on like the Next button.
function StepForm({ title, onNext, back, children }: StepFormProps) {
    // Keeps the browser from loading the page again.
    const submit = (event: FormEvent) => {
        event.preventDefault();
        onNext();
    };

    return (
        <form
            onSubmit={submit}
            noValidate
            className="w-full max-w-sm space-y-4 rounded-lg bg-white p-6 shadow"
        >
            <h1 tabIndex={-1} className="text-xl font-semibold text-slate-900 outline-none">
                {title}
            </h1>
            {children}
            <div className="flex items-center gap-2">
                {back}
                <button type="submit" className={PRIMARY}>
                    Next
                </button>
            </div>
        </form>
    );
}

interface SummaryProps {
    values: UserFormValues;
    options: UserFormOptions;
}

// What is about to be created, repeated before the password.
function Summary({ values, options }: SummaryProps) {
    const profile = profileFromForm(values);
    return (
        <dl className="space-y-2 text-sm text-slate-700">
            <div>
                <dt className="font-medium">Name</dt>
                <dd>{profile.display_name}</dd>
            </div>
            <div>
                <dt className="font-medium">Username</dt>
                <dd>{profile.username}</dd>
            </div>
            <div>
                <dt className="font-medium">Roles</dt>
                <dd>{roleNames(options, profile.role_keys)}</dd>
            </div>
            <div>
                <dt className="font-medium">MFA</dt>
                <dd>{mfaPolicyText(options, profile.role_keys, profile.mfa_policy)}</dd>
            </div>
            <div>
                <dt className="font-medium">Privileges</dt>
                <dd>
                    <RolePrivileges
                        options={options}
                        roleKeys={profile.role_keys}
                        userName={profile.display_name}
                    />
                </dd>
            </div>
        </dl>
    );
}

interface CreateUserProps {
    options: UserFormOptions;
    // Without role.manage the roles decide about MFA.
    canChooseMfa: boolean;
    onCreated: (issued: Issued) => void;
}

// The three steps of a new user.
function CreateUser({ options, canChooseMfa, onCreated }: CreateUserProps) {
    const queryClient = useQueryClient();
    const [typed, setValues] = useState(EMPTY_FORM);
    // A choice made before the permission was lost must not block the form.
    const values: UserFormValues = canChooseMfa ? typed : { ...typed, mfaPolicy: "roles" };
    const [view, setView] = useState<View>(atStep("Account"));
    const focusRef = useStepFocus(view);

    // Goes on unless the check finds something wrong with this step.
    const next = (check: typeof checkAccount, current: Step, following: Step) => {
        const error = check(values);
        setView(error ? atStep(current, error) : atStep(following));
    };

    // Creates the user once; the page shows the password from here on.
    const create = async (adminPassword: string) => {
        const created = await createUser(profileFromForm(values), adminPassword);
        refreshUsers(queryClient);
        onCreated({ username: created.user.username, password: created.temporary_password });
    };

    // Leads to where the failure can be put right.
    const handleFailure = (failure: Exclude<UserFailure, { kind: "password" }>) => {
        if (failure.kind === "form") {
            const step = failure.error.field === "roles" ? "Setup" : "Account";
            // The roles may have changed since they were loaded.
            if (step === "Setup") {
                void queryClient.invalidateQueries({ queryKey: FORM_OPTIONS_KEY });
            }
            return setView(atStep(step, failure.error));
        }
        // A refusal can mean that one's own permissions changed, so those are loaded again too.
        refreshUsers(queryClient, failure.kind === "refused");
        // Creating has no user that could have changed; the form must not stay locked anyway.
        const text =
            failure.kind === "changed"
                ? "Something went wrong. Check the users list before you try again."
                : failure.message;
        setView({ kind: "message", text });
    };

    // In place of the steps: the user may exist, so the list comes before another try.
    if (view.kind === "message") {
        return (
            <div ref={focusRef} className="max-w-sm space-y-4">
                <h1 tabIndex={-1} className="text-xl font-semibold text-slate-900 outline-none">
                    Create user
                </h1>
                <p role="alert" className="rounded bg-amber-50 p-2 text-sm text-amber-900">
                    {view.text}
                </p>
                <div className="flex items-center gap-4 text-sm">
                    <Link to="/users" className="underline">
                        Go to the users list
                    </Link>
                    <button
                        type="button"
                        onClick={() => setView(atStep("Confirm"))}
                        className={SECONDARY}
                    >
                        Back to the form
                    </button>
                </div>
            </div>
        );
    }

    const { step, error } = view;
    return (
        <div ref={focusRef} className="space-y-4">
            <StepList current={step} />
            {step === "Account" && (
                <StepForm
                    title={step}
                    onNext={() => next(checkAccount, "Account", "Setup")}
                    back={
                        <Link to="/users" className={SECONDARY}>
                            Cancel
                        </Link>
                    }
                >
                    <AccountFields values={values} error={error} onChange={setValues} />
                </StepForm>
            )}
            {step === "Setup" && (
                <StepForm
                    title={step}
                    onNext={() => next(checkRoles, "Setup", "Confirm")}
                    back={
                        <button
                            type="button"
                            onClick={() => setView(atStep("Account"))}
                            className={SECONDARY}
                        >
                            Back
                        </button>
                    }
                >
                    <RoleFields
                        options={options}
                        selected={values.roleKeys}
                        held={[]}
                        own={false}
                        error={error?.message ?? null}
                        onChange={(roleKeys) => setValues({ ...values, roleKeys })}
                    />
                    {canChooseMfa && (
                        <MfaFields
                            options={options}
                            roleKeys={values.roleKeys}
                            value={values.mfaPolicy}
                            own={false}
                            hasAuthenticator={false}
                            onChange={(mfaPolicy) => setValues({ ...values, mfaPolicy })}
                        />
                    )}
                </StepForm>
            )}
            {step === "Confirm" && (
                // Leaving this step unmounts the form, and the typed password with it.
                <UserStepUp
                    title={step}
                    submitLabel="Create user"
                    cancelLabel="Back"
                    onCancel={() => setView(atStep("Setup"))}
                    onSubmit={create}
                    onFailure={handleFailure}
                    onSessionChanged={() =>
                        setView({ kind: "message", text: "Your session changed. Try again." })
                    }
                >
                    <Summary values={values} options={options} />
                </UserStepUp>
            )}
        </div>
    );
}

// The temporary password once there is one, else the form for someone who may create users.
// Nothing is requested for someone who may not.
function CreateUserGate() {
    const [issued, setIssued] = useState<Issued | null>(null);
    const meQuery = useMe();
    const permissions = meQuery.data?.permissions;
    const canCreate = Boolean(permissions?.["user.invite"]);
    const options = useQuery({
        queryKey: FORM_OPTIONS_KEY,
        queryFn: fetchFormOptions,
        enabled: canCreate,
    });

    // Above every gate: nothing loaded in the background takes the password away.
    if (issued) {
        return (
            <TemporaryPassword username={issued.username} password={issued.password}>
                <Link to="/users" className="inline-block underline">
                    Done
                </Link>
            </TemporaryPassword>
        );
    }
    if (!permissions) return <QueryStatus query={meQuery} what="your account" />;
    if (!canCreate) {
        return <p className="text-slate-500">You do not have permission to create users.</p>;
    }
    // Waits for data, not for success, so that a failed reload keeps what was typed.
    if (!options.data) return <QueryStatus query={options} what="roles and permissions" />;
    return (
        <CreateUser
            options={options.data}
            canChooseMfa={Boolean(permissions["role.manage"])}
            onCreated={setIssued}
        />
    );
}

// Create user: keyed by who is signed in, so another person never sees what this one was shown.
export function CreateUserPage() {
    const meQuery = useMe();
    return <CreateUserGate key={meQuery.data?.user.id} />;
}
