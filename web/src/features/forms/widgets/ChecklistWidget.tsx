import { Controller, useFormContext } from "react-hook-form";
import { GroupedField, useFieldError, type WidgetProps } from "./FieldShell";

// Toggles one option and returns the selection in schema option order.
function toggleOption(selected: string[], options: string[], option: string): string[] {
    const next = selected.includes(option)
        ? selected.filter((item) => item !== option)
        : [...selected, option];
    return options.filter((candidate) => next.includes(candidate));
}

// Multiple choice from the schema's items enum; the value is an array of strings.
export function ChecklistWidget({ field, readOnly }: WidgetProps) {
    const { control } = useFormContext();
    const error = useFieldError(field.path);
    return (
        <GroupedField field={field} error={error}>
            <Controller
                control={control}
                name={field.path}
                render={({ field: controller }) => {
                    const selected = Array.isArray(controller.value)
                        ? (controller.value as string[])
                        : [];
                    return (
                        <div className="mt-1 space-y-1">
                            {field.options.map((option) => (
                                <label key={option} className="flex items-center gap-2">
                                    <input
                                        type="checkbox"
                                        checked={selected.includes(option)}
                                        disabled={readOnly}
                                        onChange={() =>
                                            controller.onChange(
                                                toggleOption(selected, field.options, option),
                                            )
                                        }
                                        onBlur={controller.onBlur}
                                    />
                                    {option}
                                </label>
                            ))}
                        </div>
                    );
                }}
            />
        </GroupedField>
    );
}
