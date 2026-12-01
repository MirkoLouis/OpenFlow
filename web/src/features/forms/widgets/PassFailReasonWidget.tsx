import { get, useFormContext, useWatch } from "react-hook-form";
import {
    GroupedField,
    INPUT_CLASS,
    useFieldError,
    useFieldId,
    type WidgetProps,
} from "./FieldShell";

const STATUSES = ["QUALIFIED", "DISQUALIFIED"];

// Qualified/disqualified choice; a non-blank reason is required when disqualified.
export function PassFailReasonWidget({ field, readOnly }: WidgetProps) {
    const { register, control } = useFormContext();
    const statusPath = `${field.path}.status`;
    const reasonPath = `${field.path}.reason`;
    const status = useWatch({ control, name: statusPath }) as string | undefined;
    const statusError = useFieldError(statusPath);
    const reasonError = useFieldError(reasonPath);
    const fieldId = useFieldId();
    return (
        <GroupedField field={field} error={statusError ?? reasonError}>
            <div className="mt-1 flex flex-col gap-2 sm:flex-row">
                <select
                    id={fieldId(field.path)}
                    aria-label={`${field.label} status`}
                    disabled={readOnly}
                    className={INPUT_CLASS}
                    {...register(statusPath)}
                >
                    <option value="">Select...</option>
                    {STATUSES.map((option) => (
                        <option key={option} value={option}>
                            {option}
                        </option>
                    ))}
                </select>
                {status === "DISQUALIFIED" && (
                    <input
                        type="text"
                        aria-label={`${field.label} reason`}
                        placeholder="Reason"
                        disabled={readOnly}
                        aria-invalid={reasonError ? true : undefined}
                        aria-describedby={reasonError ? `${fieldId(field.path)}-error` : undefined}
                        className={INPUT_CLASS}
                        {...register(reasonPath, {
                            // The input only exists while disqualified; drop its value when it goes.
                            shouldUnregister: true,
                            validate: (value: unknown, formValues: unknown) => {
                                const current = get(formValues, statusPath) as unknown;
                                if (current !== "DISQUALIFIED") return true;
                                const blank = typeof value !== "string" || value.trim() === "";
                                return blank ? "A reason is required." : true;
                            },
                        })}
                    />
                )}
            </div>
        </GroupedField>
    );
}
