import { useFormContext } from "react-hook-form";
import {
    INPUT_CLASS,
    LabeledField,
    describedByProps,
    useFieldId,
    useFieldError,
    type WidgetProps,
} from "./FieldShell";

// Numeric field; an empty input becomes undefined so it is left out of the submission.
export function NumberWidget({ field, readOnly }: WidgetProps) {
    const { register } = useFormContext();
    const error = useFieldError(field.path);
    const fieldId = useFieldId();
    return (
        <LabeledField field={field} error={error}>
            <input
                id={fieldId(field.path)}
                type="number"
                step={field.integer ? 1 : "any"}
                disabled={readOnly}
                className={INPUT_CLASS}
                {...describedByProps(fieldId(field.path), Boolean(field.help), error)}
                {...register(field.path, {
                    setValueAs: (value: unknown) =>
                        value === "" || value === undefined || value === null
                            ? undefined
                            : Number(value),
                })}
            />
        </LabeledField>
    );
}
