import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../../lib/apiClient";
import type { Job } from "../jobs/queries";

// Mirrors server BoardOut (server/openflow/schemas/board.py).
export interface BoardCardData {
    id: string;
    candidate_name: string;
    days_in_stage: number;
    version: number;
}

export interface BoardColumnData {
    stage_key: string;
    name: string;
    milestone: string;
    applications: BoardCardData[];
}

export interface Board {
    job: Job;
    columns: BoardColumnData[];
}

// Query key of one job's board; move mutations invalidate it.
export const boardQueryKey = (jobId: string) => ["board", jobId] as const;

// The job's columns and cards.
export function useBoard(jobId: string) {
    return useQuery({
        queryKey: boardQueryKey(jobId),
        queryFn: () => apiClient.get<Board>(`/api/jobs/${jobId}/board`),
    });
}
