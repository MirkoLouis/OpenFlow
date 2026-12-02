import { useFormContext } from "react-hook-form";
import {
    INPUT_CLASS,
    LabeledField,
    describedByProps,
    useFieldId,
    useFieldError,
    type WidgetProps,
} from "./FieldShell";

// Single choice from the schema's enum.
export function SelectWidget({ field, readOnly }: WidgetProps) {
    const { register } = useFormContext();
    const error = useFieldError(field.path);
    const fieldId = useFieldId();
    return (
        <LabeledField field={field} error={error}>
            <select
                id={fieldId(field.path)}
                disabled={readOnly}
                className={INPUT_CLASS}
                {...describedByProps(fieldId(field.path), Boolean(field.help), error)}
                {...register(field.path)}
            >
                <option value="">Select...</option>
                {field.options.map((option) => (
                    <option key={option} value={option}>
                        {option}
                    </option>
                ))}
            </select>
        </LabeledField>
    );
}
