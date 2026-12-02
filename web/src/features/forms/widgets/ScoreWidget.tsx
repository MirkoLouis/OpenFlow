import { Controller, useFormContext } from "react-hook-form";
import { GroupedField, useFieldError, useFieldId, type WidgetProps } from "./FieldShell";

const SCORES = [1, 2, 3, 4, 5];

// Score from 1 to 5 as five radio options; the value is a number.
export function ScoreWidget({ field, readOnly }: WidgetProps) {
    const { control } = useFormContext();
    const error = useFieldError(field.path);
    const fieldId = useFieldId();
    return (
        <GroupedField field={field} error={error}>
            <Controller
                control={control}
                name={field.path}
                render={({ field: controller }) => (
                    <div className="mt-1 flex gap-2">
                        {SCORES.map((score) => (
                            <label
                                key={score}
                                className="flex items-center gap-1 rounded border border-slate-300 px-3 py-1.5"
                            >
                                <input
                                    type="radio"
                                    id={`${fieldId(field.path)}-${score}`}
                                    name={field.path}
                                    value={score}
                                    checked={controller.value === score}
                                    disabled={readOnly}
                                    onChange={() => controller.onChange(score)}
                                    onBlur={controller.onBlur}
                                />
                                {score}
                            </label>
                        ))}
                    </div>
                )}
            />
        </GroupedField>
    );
}
