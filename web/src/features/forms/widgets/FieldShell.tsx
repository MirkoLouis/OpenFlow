import { createContext, useContext, type ReactNode } from "react";
import { get, useFormContext } from "react-hook-form";
import type { FormField } from "../schema";

export interface WidgetProps {
    field: FormField;
    readOnly: boolean;
}

// Per-form id prefix, so several forms on one page never share element ids.
export const FormIdContext = createContext("form");

// Builds DOM ids of a field's elements from the form prefix and the dotted path.
export function useFieldId(): (path: string) => string {
    const prefix = useContext(FormIdContext);
    return (path) => `${prefix}-${path}`;
}

// The message of the form error at a path (or undefined when valid).
export function useFieldError(path: string): string | undefined {
    const {
        formState: { errors },
    } = useFormContext();
    const error: unknown = get(errors, path);
    const message = (error as { message?: unknown } | undefined)?.message;
    return typeof message === "string" && message !== "" ? message : undefined;
}

// Accessibility attributes tying an input to its help and error text.
export function describedByProps(baseId: string, hasHelp: boolean, error: string | undefined) {
    const ids = [hasHelp ? `${baseId}-help` : "", error ? `${baseId}-error` : ""];
    return {
        "aria-invalid": error ? true : undefined,
        "aria-describedby": ids.filter(Boolean).join(" ") || undefined,
    };
}

// Help and error text under a field.
export function FieldMessages({ field, error }: { field: FormField; error: string | undefined }) {
    const fieldId = useFieldId();
    return (
        <>
            {field.help && (
                <p id={`${fieldId(field.path)}-help`} className="mt-1 text-sm text-slate-500">
                    {field.help}
                </p>
            )}
            {error && (
                <p id={`${fieldId(field.path)}-error`} className="mt-1 text-sm text-red-700">
                    {error}
                </p>
            )}
        </>
    );
}

// Frame of a single-input field: label above the input, messages below.
export function LabeledField({
    field,
    error,
    children,
}: {
    field: FormField;
    error: string | undefined;
    children: ReactNode;
}) {
    const fieldId = useFieldId();
    return (
        <div>
            <label
                htmlFor={fieldId(field.path)}
                data-testid="field-label"
                className="block text-sm font-medium text-slate-700"
            >
                {field.label}
            </label>
            {children}
            <FieldMessages field={field} error={error} />
        </div>
    );
}

// Frame of a multi-input field (radio group, checklist): fieldset with a legend.
export function GroupedField({
    field,
    error,
    children,
}: {
    field: FormField;
    error: string | undefined;
    children: ReactNode;
}) {
    const fieldId = useFieldId();
    return (
        <fieldset {...describedByProps(fieldId(field.path), Boolean(field.help), error)}>
            <legend data-testid="field-label" className="text-sm font-medium text-slate-700">
                {field.label}
            </legend>
            {children}
            <FieldMessages field={field} error={error} />
        </fieldset>
    );
}

export const INPUT_CLASS =
    "mt-1 w-full rounded border border-slate-300 px-3 py-2 disabled:bg-slate-100 disabled:text-slate-700";
