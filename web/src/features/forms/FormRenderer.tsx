import { useEffect, useId, useMemo } from "react";
import { FormProvider, useForm } from "react-hook-form";
import { buildFields, pruneEmpty, type FormField, type Widget } from "./schema";
import { FormIdContext, type WidgetProps } from "./widgets/FieldShell";
import { ChecklistWidget } from "./widgets/ChecklistWidget";
import { DateWidget } from "./widgets/DateWidget";
import { NumberWidget } from "./widgets/NumberWidget";
import { PassFailReasonWidget } from "./widgets/PassFailReasonWidget";
import { ScoreWidget } from "./widgets/ScoreWidget";
import { SelectWidget } from "./widgets/SelectWidget";
import { TextWidget } from "./widgets/TextWidget";

// A field error reported by the server (submission.invalid details.fields).
export interface ServerFieldError {
    path: string;
    message: string;
}

export interface FormRendererProps {
    jsonSchema: Record<string, unknown>;
    uiSchema: Record<string, unknown>;
    defaultValues?: Record<string, unknown>;
    readOnly?: boolean;
    onSubmit: (data: Record<string, unknown>) => void;
    serverErrors?: ServerFieldError[];
    isSubmitting?: boolean;
}

// Stable default so the server-error effect does not re-run on every render.
const NO_SERVER_ERRORS: ServerFieldError[] = [];

const WIDGET_COMPONENTS: Record<Widget, (props: WidgetProps) => React.ReactNode> = {
    text: TextWidget,
    number: NumberWidget,
    date: DateWidget,
    select: SelectWidget,
    score_1_5: ScoreWidget,
    pass_fail_reason: PassFailReasonWidget,
    checklist: ChecklistWidget,
};

// Renders one field with the widget its ui_schema names.
function FieldView({ field, readOnly }: { field: FormField; readOnly: boolean }) {
    const Widget = WIDGET_COMPONENTS[field.widget];
    return <Widget field={field} readOnly={readOnly} />;
}

// Renders a JSON Schema + ui_schema form with React Hook Form; submits pruned data.
export function FormRenderer({
    jsonSchema,
    uiSchema,
    defaultValues,
    readOnly = false,
    onSubmit,
    serverErrors = NO_SERVER_ERRORS,
    isSubmitting = false,
}: FormRendererProps) {
    const formId = useId();
    const fields = useMemo(() => buildFields(jsonSchema, uiSchema), [jsonSchema, uiSchema]);
    const methods = useForm({ defaultValues });
    const { handleSubmit, setError, clearErrors } = methods;
    const rootError = methods.formState.errors.root?.server?.message;

    // Show the server's field errors on their inputs; an empty path is a form-level error.
    useEffect(() => {
        clearErrors();
        // One manual error per reported path.
        for (const { path, message } of serverErrors) {
            setError(path === "" ? "root.server" : path, { type: "server", message });
        }
    }, [serverErrors, setError, clearErrors]);

    return (
        <FormIdContext value={formId}>
            <FormProvider {...methods}>
                <form
                    noValidate
                    onSubmit={(event) => {
                        void handleSubmit((values) => {
                            const pruned = pruneEmpty(values);
                            onSubmit((pruned ?? {}) as Record<string, unknown>);
                        })(event);
                    }}
                    className="space-y-4"
                >
                    {rootError && (
                        <p role="alert" className="rounded bg-red-50 p-2 text-sm text-red-700">
                            {rootError}
                        </p>
                    )}
                    {fields.map((field) => (
                        <FieldView key={field.path} field={field} readOnly={readOnly} />
                    ))}
                    {!readOnly && (
                        <button
                            type="submit"
                            disabled={isSubmitting}
                            className="rounded bg-slate-900 px-3 py-1.5 text-white disabled:opacity-60"
                        >
                            Save
                        </button>
                    )}
                </form>
            </FormProvider>
        </FormIdContext>
    );
}
