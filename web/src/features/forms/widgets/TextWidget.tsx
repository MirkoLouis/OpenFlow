import { useFormContext } from "react-hook-form";
import {
    INPUT_CLASS,
    LabeledField,
    describedByProps,
    useFieldId,
    useFieldError,
    type WidgetProps,
} from "./FieldShell";

// Free text (multi-line) field.
export function TextWidget({ field, readOnly }: WidgetProps) {
    const { register } = useFormContext();
    const error = useFieldError(field.path);
    const fieldId = useFieldId();
    return (
        <LabeledField field={field} error={error}>
            <textarea
                id={fieldId(field.path)}
                rows={3}
                disabled={readOnly}
                className={INPUT_CLASS}
                {...describedByProps(fieldId(field.path), Boolean(field.help), error)}
                {...register(field.path)}
            />
        </LabeledField>
    );
}
