import type { MfaPolicy, UserFormOptions } from "./usersApi";

// Whether MFA is required of someone who follows the chosen roles.
function rolesRequireMfa(options: UserFormOptions, roleKeys: string[]): boolean {
    return options.roles.some((role) => role.requires_mfa && roleKeys.includes(role.key));
}

// "(now: required)" or "(now: not required)" for the chosen roles.
function rolesNow(options: UserFormOptions, roleKeys: string[]): string {
    return `(now: ${rolesRequireMfa(options, roleKeys) ? "required" : "not required"})`;
}

// The setting in words, for the summary before a user is created.
export function mfaPolicyText(
    options: UserFormOptions,
    roleKeys: string[],
    policy: MfaPolicy,
): string {
    if (policy === "roles") return `Follows the roles ${rolesNow(options, roleKeys)}`;
    return policy === "required" ? "Required" : "Not required";
}

interface MfaFieldsProps {
    options: UserFormOptions;
    // The roles as ticked in the form.
    roleKeys: string[];
    value: MfaPolicy;
    // One's own setting is shown, not changed.
    own: boolean;
    hasAuthenticator: boolean;
    onChange: (policy: MfaPolicy) => void;
}

// Whether this user must use MFA: as their roles say, always or never.
export function MfaFields(props: MfaFieldsProps) {
    const { options, roleKeys, value, own, hasAuthenticator, onChange } = props;
    const describedBy = [own && "user-mfa-own", !options.mfa_enforced && "user-mfa-off"]
        .filter(Boolean)
        .join(" ");

    // One of the three choices.
    const choice = (policy: MfaPolicy, label: string) => (
        <label className="flex items-center gap-2 text-sm text-slate-700">
            <input
                type="radio"
                name="user-mfa"
                checked={value === policy}
                disabled={own}
                onChange={() => onChange(policy)}
            />
            {label}
        </label>
    );

    return (
        <fieldset aria-describedby={describedBy || undefined} className="space-y-2">
            <legend className="text-sm font-medium text-slate-700">MFA</legend>
            {own && (
                <p id="user-mfa-own" className="text-sm text-slate-700">
                    Someone else has to change your MFA setting.
                </p>
            )}
            {!options.mfa_enforced && (
                <p id="user-mfa-off" className="text-sm text-slate-700">
                    This installation does not require MFA, so this setting has no effect.
                </p>
            )}
            {choice("roles", `Follow the roles ${rolesNow(options, roleKeys)}`)}
            {choice("required", "Required")}
            {choice("not_required", "Not required")}
            {hasAuthenticator && value === "not_required" && (
                <p role="status" className="ml-6 text-sm text-slate-700">
                    Their authenticator stays on until they turn it off.
                </p>
            )}
        </fieldset>
    );
}
