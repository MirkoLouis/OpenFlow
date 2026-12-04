import { useMemo } from "react";
import { QueryStatus } from "../../components/QueryStatus";
import { ERROR_CODES, errorMessage, fieldErrors, hasErrorCode } from "../../lib/apiErrors";
import { useMe } from "../auth/useMe";
import { FormRenderer } from "../forms/FormRenderer";
import { useSubmissions, useSubmitForm, type ApplicationDetail, type CurrentForm } from "./queries";

// The current stage's form: own submission editable, others' read-only when the API returns them.
export function StageForm({
    application,
    form,
}: {
    application: ApplicationDetail;
    form: CurrentForm;
}) {
    const { data: me } = useMe();
    const submissionsQuery = useSubmissions(application.id);
    const submit = useSubmitForm(application.id, application.current_stage_key);
    const submitErrors = useMemo(() => fieldErrors(submit.error), [submit.error]);

    // Wait for the existing submissions so the form is prefilled before it is shown.
    if (submissionsQuery.isPending) {
        return (
            <p role="status" className="text-sm text-slate-600">
                Loading...
            </p>
        );
    }

    // Only a missing view permission means "no submissions"; any other failure must not show an
    // empty form, since saving it would overwrite the stored submission.
    const noViewPermission = hasErrorCode(
        submissionsQuery.error,
        ERROR_CODES.authzMissingPermission,
    );
    if (submissionsQuery.isError && !noViewPermission) {
        return <QueryStatus query={submissionsQuery} what="your evaluation" />;
    }

    const stageSubmissions = (submissionsQuery.data ?? []).filter(
        (item) => item.stage_key === application.current_stage_key,
    );
    const own = stageSubmissions.find((item) => item.evaluator.id === me?.user.id);
    const others = stageSubmissions.filter((item) => item !== own);

    // Creating needs evaluation.submit; changing an existing submission needs the edit permission.
    const permissions = me?.permissions ?? {};
    const canEditOwn = own
        ? Boolean(permissions["evaluation.edit_after_submit"])
        : Boolean(permissions["evaluation.submit"]);
    // Nothing to show: no editable form and no existing own submission.
    const showOwnForm = canEditOwn || own !== undefined;

    return (
        <div className="space-y-4">
            {showOwnForm && (
                <div>
                    <h3 className="mb-2 text-sm font-semibold text-slate-700">Your evaluation</h3>
                    <FormRenderer
                        // Remount with fresh defaults whenever the stored submission changes.
                        key={`${application.current_stage_key}:${own?.updated_at ?? "new"}`}
                        jsonSchema={form.json_schema}
                        uiSchema={form.ui_schema}
                        defaultValues={own?.data}
                        readOnly={!canEditOwn}
                        onSubmit={(data) => submit.mutate(data)}
                        serverErrors={submitErrors}
                        isSubmitting={submit.isPending}
                    />
                    {submit.isError && submitErrors.length === 0 && (
                        <p role="alert" className="mt-2 text-sm text-red-700">
                            {errorMessage(submit.error, "Could not save the evaluation.")}
                        </p>
                    )}
                    {submit.isSuccess && (
                        <p role="status" className="mt-2 text-sm text-green-700">
                            Saved.
                        </p>
                    )}
                </div>
            )}
            {others.map((item) => (
                <section key={item.id} aria-label={`Submission by ${item.evaluator.display_name}`}>
                    <h3 className="mb-2 text-sm font-semibold text-slate-700">
                        {item.evaluator.display_name}
                    </h3>
                    <FormRenderer
                        jsonSchema={form.json_schema}
                        uiSchema={form.ui_schema}
                        defaultValues={item.data}
                        readOnly
                        onSubmit={() => undefined}
                    />
                </section>
            ))}
        </div>
    );
}
