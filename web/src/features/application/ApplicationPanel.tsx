import { Link, useParams } from "react-router";
import { QueryStatus, hasNoData } from "../../components/QueryStatus";
import { useMe } from "../auth/useMe";
import { DocumentList } from "../documents/DocumentList";
import { History } from "./History";
import { MoveButtons } from "./MoveButtons";
import { StageForm } from "./StageForm";
import { useApplication } from "./queries";

// Side panel of one application: candidate, stage form, history and move buttons.
export function ApplicationPanel() {
    const { jobId = "", applicationId = "" } = useParams();
    const applicationQuery = useApplication(applicationId);
    const application = applicationQuery.data;
    const { data: me } = useMe();
    const canViewDocuments = Boolean(me?.permissions["document.view"]);

    // Loading or error state.
    if (hasNoData(applicationQuery) || !application) {
        return (
            <aside className="w-full max-w-md shrink-0 rounded-lg border border-slate-200 bg-white p-4">
                <QueryStatus query={applicationQuery} what="the application" />
            </aside>
        );
    }

    const { candidate } = application;
    return (
        <aside
            aria-label="Application"
            className="w-full max-w-md shrink-0 space-y-5 rounded-lg border border-slate-200 bg-white p-4"
        >
            <div className="flex items-start justify-between gap-3">
                <div>
                    <h2 className="text-lg font-semibold text-slate-900">{candidate.full_name}</h2>
                    {/* Contact details arrive only with candidate.view_sensitive. */}
                    {candidate.email && <p className="text-sm text-slate-600">{candidate.email}</p>}
                    {candidate.phone && <p className="text-sm text-slate-600">{candidate.phone}</p>}
                    <p className="mt-1 text-sm text-slate-600">
                        Stage: {application.current_stage_name}
                    </p>
                </div>
                <Link to={`/jobs/${jobId}`} className="text-sm text-slate-600 underline">
                    Close
                </Link>
            </div>

            <section className="space-y-2">
                <h3 className="text-sm font-semibold text-slate-700">Move</h3>
                <MoveButtons application={application} />
            </section>

            {application.current_form && (
                <section className="space-y-2">
                    <h3 className="text-sm font-semibold text-slate-700">Stage form</h3>
                    {/* Keyed by stage so the save state ("Saved.") resets when the stage changes. */}
                    <StageForm
                        key={application.current_stage_key}
                        application={application}
                        form={application.current_form}
                    />
                </section>
            )}

            <section className="space-y-2">
                <h3 className="text-sm font-semibold text-slate-700">History</h3>
                <History entries={application.history} />
            </section>

            {canViewDocuments && (
                <section aria-label="Documents" className="space-y-2">
                    <h3 className="text-sm font-semibold text-slate-700">Documents</h3>
                    <DocumentList applicationId={application.id} />
                </section>
            )}
        </aside>
    );
}
