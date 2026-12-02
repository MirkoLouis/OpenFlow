import { useFormContext } from "react-hook-form";
import {
    INPUT_CLASS,
    LabeledField,
    describedByProps,
    useFieldId,
    useFieldError,
    type WidgetProps,
} from "./FieldShell";

// Date field; the browser date input yields an ISO yyyy-mm-dd string.
export function DateWidget({ field, readOnly }: WidgetProps) {
    const { register } = useFormContext();
    const error = useFieldError(field.path);
    const fieldId = useFieldId();
    return (
        <LabeledField field={field} error={error}>
            <input
                id={fieldId(field.path)}
                type="date"
                disabled={readOnly}
                className={INPUT_CLASS}
                {...describedByProps(fieldId(field.path), Boolean(field.help), error)}
                {...register(field.path)}
            />
        </LabeledField>
    );
}
