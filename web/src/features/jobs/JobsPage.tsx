import { Link } from "react-router";
import { QueryStatus, hasNoData } from "../../components/QueryStatus";
import { useJobs } from "./queries";

// Jobs list: one linked row per job, with loading, error and empty states.
export function JobsPage() {
    const jobsQuery = useJobs();
    const jobs = jobsQuery.data;

    // Loading or error state.
    if (hasNoData(jobsQuery) || !jobs) return <QueryStatus query={jobsQuery} what="jobs" />;

    // Empty state.
    if (jobs.length === 0) return <p className="text-slate-500">No jobs yet.</p>;

    return (
        <div>
            <h1 className="mb-4 text-xl font-semibold text-slate-900">Jobs</h1>
            <ul className="space-y-2">
                {jobs.map((job) => (
                    <li key={job.id}>
                        <Link
                            to={`/jobs/${job.id}`}
                            className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-white px-4 py-3 hover:border-slate-400"
                        >
                            <span className="font-medium text-slate-900">{job.title}</span>
                            <span className="text-sm text-slate-600">
                                {[job.department, job.location].filter(Boolean).join(" · ")}
                                {" · "}
                                {job.status}
                            </span>
                        </Link>
                    </li>
                ))}
            </ul>
        </div>
    );
}
