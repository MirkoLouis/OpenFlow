import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../../lib/apiClient";

// Mirrors the job queue ops schemas in server/openflow/schemas/jobs_queue.py.
export type JobQueueStatus = "queued" | "running" | "succeeded" | "dead" | "cancelled";

export const JOB_QUEUE_STATUSES: JobQueueStatus[] = [
    "queued",
    "running",
    "succeeded",
    "dead",
    "cancelled",
];

export interface JobErrorOrigin {
    module: string | null;
    function: string | null;
}

// Only `code` is guaranteed; a partially stored error must not break the view.
export interface JobError {
    code: string;
    kind?: string | null;
    retryable?: boolean | null;
    message?: string | null;
    details?: Record<string, unknown> | null;
    origin?: JobErrorOrigin | null;
}

export interface QueueJob {
    id: string;
    kind: string;
    status: JobQueueStatus;
    attempts: number;
    max_attempts: number;
    run_at: string;
    locked_until: string | null;
    application_id: string | null;
    // The posting the application belongs to; null when the job has no application.
    job_id: string | null;
    source_transition_id: string | null;
    last_error: JobError | null;
    created_at: string;
    // Last claim or retry, not a general modification time.
    updated_at: string;
    finished_at: string | null;
}

export interface JobAttempt {
    id: string;
    attempt: number;
    started_at: string | null;
    finished_at: string;
    outcome: string;
    error: JobError | null;
    worker_id: string | null;
}

export interface JobList {
    items: QueueJob[];
    next_before: string | null;
    counts: Record<string, number>;
}

export interface JobDetail {
    job: QueueJob;
    attempts: JobAttempt[];
}

// Query-string filters of GET /api/jobs-queue (dates are timezone-aware ISO strings).
export interface JobsQueueFilters {
    status?: JobQueueStatus;
    kind?: string;
    code?: string;
    application_id?: string;
    created_from?: string;
    created_to?: string;
    before?: string;
    limit?: number;
}

export const JOBS_QUEUE_KEY = "jobs-queue";
const REFETCH_INTERVAL_MS = 10_000;

// Builds the query string from the filters that are set.
function toQueryString(filters: JobsQueueFilters): string {
    const params = new URLSearchParams();
    // Skip unset filters.
    for (const [key, value] of Object.entries(filters)) {
        if (value === undefined || value === "") continue;
        params.set(key, String(value));
    }
    const text = params.toString();
    return text === "" ? "" : `?${text}`;
}

// The job list as keyset pages (cursor = next_before) with status counts, refreshed every
// 10 seconds. A new filter set is a new key, so paging restarts at the first page.
export function useJobsQueue(filters: JobsQueueFilters) {
    return useInfiniteQuery({
        queryKey: [JOBS_QUEUE_KEY, filters],
        queryFn: ({ pageParam }) =>
            apiClient.get<JobList>(
                `/api/jobs-queue${toQueryString({ ...filters, before: pageParam })}`,
            ),
        initialPageParam: undefined as string | undefined,
        getNextPageParam: (lastPage) => lastPage.next_before ?? undefined,
        refetchInterval: REFETCH_INTERVAL_MS,
    });
}

// One job with its attempt history; only fetched while `enabled` (row expanded).
export function useJobDetail(id: string, enabled: boolean) {
    return useQuery({
        queryKey: [JOBS_QUEUE_KEY, "detail", id],
        queryFn: () => apiClient.get<JobDetail>(`/api/jobs-queue/${id}`),
        enabled,
    });
}

// Re-queues a dead job and refreshes every jobs-queue query on success.
export function useRetryJob() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (id: string) => apiClient.post<QueueJob>(`/api/jobs-queue/${id}/retry`),
        onSuccess: () => queryClient.invalidateQueries({ queryKey: [JOBS_QUEUE_KEY] }),
    });
}
