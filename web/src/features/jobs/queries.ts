import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../../lib/apiClient";
import type { QuerySwitches } from "../../lib/queryOptions";

// Mirrors server JobOut (server/openflow/schemas/jobs.py).
export interface Job {
    id: string;
    title: string;
    department: string | null;
    location: string | null;
    headcount: number;
    status: "draft" | "open" | "closed";
    pipeline_version_id: string;
    opens_at: string | null;
    closes_at: string | null;
    created_by: string | null;
    created_at: string;
}

export const JOBS_QUERY_KEY = ["jobs"] as const;

// Jobs visible to the current user.
export function useJobs(switches: QuerySwitches = {}) {
    return useQuery({
        queryKey: JOBS_QUERY_KEY,
        queryFn: () => apiClient.get<Job[]>("/api/jobs"),
        enabled: switches.enabled ?? true,
        refetchInterval: switches.refetchInterval,
    });
}
