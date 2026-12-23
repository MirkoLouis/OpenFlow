import type { AccountField, FormError, UserFormValues } from "./userForm";

const INPUT = "mt-1 w-full rounded border border-slate-300 px-3 py-2";
const LABEL = "block text-sm font-medium text-slate-700";

// The three fields in the order shown.
const FIELDS: { field: AccountField; label: string; type: "text" | "email" }[] = [
    { field: "displayName", label: "Name", type: "text" },
    { field: "username", label: "Username", type: "text" },
    { field: "email", label: "Email (optional)", type: "email" },
];

interface AccountFieldsProps {
    values: UserFormValues;
    error: FormError | null;
    onChange: (values: UserFormValues) => void;
}

// Name, username and email address, each with its error.
export function AccountFields({ values, error, onChange }: AccountFieldsProps) {
    return (
        <>
            {FIELDS.map(({ field, label, type }) => {
                const message = error?.field === field ? error.message : null;
                return (
                    <div key={field}>
                        <label htmlFor={`user-${field}`} className={LABEL}>
                            {label}
                        </label>
                        <input
                            id={`user-${field}`}
                            type={type}
                            // Another person's data: the browser must not fill in the admin's own.
                            autoComplete="off"
                            autoCapitalize={field === "displayName" ? "words" : "off"}
                            spellCheck={false}
                            aria-invalid={message ? true : undefined}
                            aria-describedby={message ? `user-${field}-error` : undefined}
                            data-error={message ? true : undefined}
                            value={values[field]}
                            onChange={(event) =>
                                onChange({ ...values, [field]: event.target.value })
                            }
                            className={INPUT}
                        />
                        {message && (
                            <p
                                id={`user-${field}-error`}
                                role="alert"
                                className="mt-1 text-sm text-red-700"
                            >
                                {message}
                            </p>
                        )}
                    </div>
                );
            })}
        </>
    );
}
