import { Privileges } from "./Privileges";
import { combineGrants } from "./userForm";
import type { UserFormOptions } from "./usersApi";

// The names of the chosen roles, in the order of the form.
export function roleNames(options: UserFormOptions, roleKeys: string[]): string {
    return options.roles
        .filter((role) => roleKeys.includes(role.key))
        .map((role) => role.name)
        .join(", ");
}

interface RolePrivilegesProps {
    options: UserFormOptions;
    roleKeys: string[];
    userName: string;
}

// What the chosen roles allow together.
export function RolePrivileges({ options, roleKeys, userName }: RolePrivilegesProps) {
    const chosen = options.roles.filter((role) => roleKeys.includes(role.key));
    return (
        <Privileges
            grants={combineGrants(chosen.map((role) => role.grants))}
            areas={options.areas}
            userName={userName}
        />
    );
}

interface RoleFieldsProps {
    options: UserFormOptions;
    selected: string[];
    // The roles the user holds already; empty for a new user.
    held: string[];
    // One's own roles are shown, not changed.
    own: boolean;
    error: string | null;
    // Where a heading already says "Roles".
    hideLegend?: boolean;
    onChange: (roleKeys: string[]) => void;
}

// One checkbox per role; those beyond the caller's own privileges cannot be chosen.
export function RoleFields(props: RoleFieldsProps) {
    const { options, selected, held, own, error } = props;
    const describedBy = [own && "user-roles-own", error && "user-roles-error"]
        .filter(Boolean)
        .join(" ");

    // Adds or removes one role.
    const toggle = (key: string, checked: boolean) =>
        props.onChange(checked ? [...selected, key] : selected.filter((other) => other !== key));

    return (
        <fieldset
            // Focusable so that an error about the roles can move the focus here.
            tabIndex={-1}
            aria-describedby={describedBy || undefined}
            data-error={error ? true : undefined}
            className="space-y-2"
        >
            <legend className={props.hideLegend ? "sr-only" : "text-sm font-medium text-slate-700"}>
                Roles
            </legend>
            {own && (
                <p id="user-roles-own" className="text-sm text-slate-700">
                    Someone else has to change your roles.
                </p>
            )}
            {error && (
                <p id="user-roles-error" role="alert" className="text-sm text-red-700">
                    {error}
                </p>
            )}
            {options.roles.map((role) => {
                const checked = selected.includes(role.key);
                // One's own roles are all disabled with one note above, not one per role.
                const beyond = !own && !role.assignable;
                // A role ticked here that stopped being assignable can still be unticked.
                const locked = beyond && !(checked && !held.includes(role.key));
                return (
                    <div key={role.key}>
                        <label className="flex items-center gap-2 text-sm text-slate-700">
                            <input
                                type="checkbox"
                                checked={checked}
                                disabled={own || locked}
                                aria-describedby={beyond ? `user-role-${role.key}` : undefined}
                                onChange={(event) => toggle(role.key, event.target.checked)}
                            />
                            {role.name}
                        </label>
                        {beyond && (
                            <p id={`user-role-${role.key}`} className="ml-6 text-sm text-slate-500">
                                Has privileges you do not have.
                            </p>
                        )}
                    </div>
                );
            })}
        </fieldset>
    );
}
