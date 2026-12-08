import { useState } from "react";
import { Link } from "react-router";
import { QueryStatus, hasNoData } from "../../components/QueryStatus";
import { errorMessage } from "../../lib/apiErrors";
import { useMe } from "../auth/useMe";
import {
    JOB_QUEUE_STATUSES,
    useJobDetail,
    useJobsQueue,
    useRetryJob,
    type JobError,
    type JobQueueStatus,
    type QueueJob,
} from "./queries";

// Formats an ISO timestamp for display, or a dash when absent.
function formatTime(value: string | null): string {
    return value ? new Date(value).toLocaleString() : "-";
}

// "code (module.function)" for a recorded error, or a dash when there is none.
function formatError(error: JobError | null): string {
    if (!error) return "-";
    const origin = [error.origin?.module, error.origin?.function].filter(Boolean).join(".");
    return origin ? `${error.code} (${origin})` : error.code;
}

// Attempt history of one job, loaded when its row is expanded.
function AttemptHistory({ jobId }: { jobId: string }) {
    const detail = useJobDetail(jobId, true);
    // Loading or error state.
    if (hasNoData(detail) || !detail.data) return <QueryStatus query={detail} what="attempts" />;
    // Empty state.
    if (detail.data.attempts.length === 0) return <p className="text-slate-500">No attempts.</p>;
    return (
        <ul className="space-y-1 text-sm text-slate-700">
            {detail.data.attempts.map((attempt) => (
                <li key={attempt.id}>
                    <span>{`#${attempt.attempt} ${attempt.outcome}`}</span>
                    {` - ${formatTime(attempt.finished_at)} - `}
                    <span>{attempt.worker_id ?? "-"}</span>
                    {attempt.error && ` - ${formatError(attempt.error)} `}
                    {attempt.error?.message && <span>{attempt.error.message}</span>}
                </li>
            ))}
        </ul>
    );
}

// The application id, linked to its board panel when the posting id is known.
function ApplicationCell({ job }: { job: QueueJob }) {
    if (!job.application_id) return <>-</>;
    // Without the posting id the panel route cannot be built: show plain text.
    if (!job.job_id) return <span>{job.application_id}</span>;
    return (
        <Link
            to={`/jobs/${job.job_id}/applications/${job.application_id}`}
            className="text-slate-900 underline"
        >
            {job.application_id}
        </Link>
    );
}

interface JobRowProps {
    job: QueueJob;
    canRetry: boolean;
    retrying: boolean;
    onRetry: (id: string) => void;
}

// One job row plus its expandable attempt history.
function JobRow({ job, canRetry, retrying, onRetry }: JobRowProps) {
    const [expanded, setExpanded] = useState(false);
    return (
        <>
            <tr className="border-t border-slate-200">
                <td className="px-3 py-2">
                    <button
                        type="button"
                        aria-expanded={expanded}
                        aria-label={expanded ? "Hide attempts" : "Show attempts"}
                        onClick={() => setExpanded(!expanded)}
                        className="mr-2 text-slate-500"
                    >
                        {expanded ? "-" : "+"}
                    </button>
                    <span>{job.kind}</span>
                </td>
                <td className="px-3 py-2">
                    <ApplicationCell job={job} />
                </td>
                <td className="px-3 py-2">{job.status}</td>
                <td className="px-3 py-2">{`${job.attempts} / ${job.max_attempts}`}</td>
                <td className="px-3 py-2">{formatError(job.last_error)}</td>
                <td className="px-3 py-2">{formatTime(job.run_at)}</td>
                <td className="px-3 py-2">
                    {canRetry && job.status === "dead" && (
                        <button
                            type="button"
                            disabled={retrying}
                            onClick={() => onRetry(job.id)}
                            className="rounded border border-slate-300 px-2 py-1 disabled:opacity-60"
                        >
                            Retry
                        </button>
                    )}
                </td>
            </tr>
            {expanded && (
                <tr className="bg-slate-50">
                    <td colSpan={7} className="px-6 py-2">
                        <AttemptHistory jobId={job.id} />
                    </td>
                </tr>
            )}
        </>
    );
}

// Operations: background job queue with status counts, filter, attempts and dead-job retry.
export function OperationsPage() {
    const [status, setStatus] = useState<JobQueueStatus | "">("");
    const { data: me } = useMe();
    const jobsQuery = useJobsQueue(status === "" ? {} : { status });
    const retry = useRetryJob();
    // Counts come from the first page; rows are all loaded pages in order.
    const list = jobsQuery.data?.pages[0];
    const items = jobsQuery.data?.pages.flatMap((page) => page.items) ?? [];
    // A new retry clears the previous attempt's error so a stale message never lingers.
    const startRetry = (id: string) => {
        retry.reset();
        retry.mutate(id);
    };
    const canRetry = Boolean(me?.permissions["jobs.retry"]);

    // Loading, or the first page failed. A later failure keeps the loaded rows (see below).
    if (!list) return <QueryStatus query={jobsQuery} what="jobs" />;

    return (
        <div>
            <h1 className="mb-4 text-xl font-semibold text-slate-900">Operations</h1>
            <div className="mb-4 flex flex-wrap items-center gap-4 text-sm text-slate-700">
                {/* One count per status. */}
                {JOB_QUEUE_STATUSES.map((name) => (
                    <span key={name}>{`${name}: ${list.counts[name] ?? 0}`}</span>
                ))}
                <label className="flex items-center gap-2">
                    Status
                    <select
                        value={status}
                        onChange={(event) => setStatus(event.target.value as JobQueueStatus | "")}
                        className="rounded border border-slate-300 px-2 py-1"
                    >
                        <option value="">All</option>
                        {JOB_QUEUE_STATUSES.map((name) => (
                            <option key={name} value={name}>
                                {name}
                            </option>
                        ))}
                    </select>
                </label>
            </div>
            {retry.isError && (
                <p role="alert" className="mb-2 text-sm text-red-700">
                    {errorMessage(retry.error, "Could not retry the job.")}
                </p>
            )}
            {items.length === 0 ? (
                <p className="text-slate-500">No jobs.</p>
            ) : (
                <table className="w-full rounded border border-slate-200 bg-white text-left text-sm">
                    <thead className="text-slate-600">
                        <tr>
                            <th className="px-3 py-2">Kind</th>
                            <th className="px-3 py-2">Application</th>
                            <th className="px-3 py-2">Status</th>
                            <th className="px-3 py-2">Attempts</th>
                            <th className="px-3 py-2">Last error</th>
                            <th className="px-3 py-2">Next run</th>
                            <th className="px-3 py-2" />
                        </tr>
                    </thead>
                    <tbody>
                        {items.map((job) => (
                            <JobRow
                                key={job.id}
                                job={job}
                                canRetry={canRetry}
                                retrying={retry.isPending}
                                onRetry={startRetry}
                            />
                        ))}
                    </tbody>
                </table>
            )}
            {jobsQuery.isFetchNextPageError && (
                <p role="alert" className="mt-2 text-sm text-red-700">
                    Could not load more jobs. Try again with Load more.
                </p>
            )}
            {jobsQuery.hasNextPage && (
                <button
                    type="button"
                    disabled={jobsQuery.isFetchingNextPage}
                    onClick={() => void jobsQuery.fetchNextPage()}
                    className="mt-3 rounded border border-slate-300 px-3 py-1.5 text-sm disabled:opacity-60"
                >
                    Load more
                </button>
            )}
        </div>
    );
}
