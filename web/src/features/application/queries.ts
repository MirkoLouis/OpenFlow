import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../../lib/apiClient";
import { boardQueryKey } from "../board/queries";
import type { Job } from "../jobs/queries";

// Mirrors server ApplicationDetailOut (server/openflow/schemas/board.py).
export interface HistoryEntry {
    from_stage: string | null;
    to_stage: string;
    actor: { id: string; display_name: string } | null;
    reason: string | null;
    gate_overridden: boolean;
    at: string;
}

export interface AllowedMove {
    to_stage: string;
    name: string;
    requires_reason: boolean;
    gate_ok: boolean | null;
}

export interface CurrentForm {
    key: string;
    json_schema: Record<string, unknown>;
    ui_schema: Record<string, unknown>;
}

export interface Candidate {
    id: string;
    full_name: string;
    email: string | null;
    phone: string | null;
}

export interface ApplicationDetail {
    id: string;
    version: number;
    current_stage_key: string;
    job: Job;
    candidate: Candidate;
    history: HistoryEntry[];
    allowed_moves: AllowedMove[];
    current_form: CurrentForm | null;
}

// Mirrors server SubmissionOut (server/openflow/schemas/submissions.py).
export interface Submission {
    id: string;
    stage_key: string;
    form_key: string;
    evaluator: { id: string; display_name: string };
    data: Record<string, unknown>;
    submitted_at: string;
    updated_at: string;
}

// Body of POST /api/applications/{id}/moves minus the version, which the hook adds.
export interface MoveInput {
    to_stage: string;
    reason?: string;
    override_gate?: boolean;
}

export const applicationQueryKey = (applicationId: string) =>
    ["application", applicationId] as const;
export const submissionsQueryKey = (applicationId: string) =>
    ["submissions", applicationId] as const;

// One application with history, allowed moves and the current stage form.
export function useApplication(applicationId: string) {
    return useQuery({
        queryKey: applicationQueryKey(applicationId),
        queryFn: () => apiClient.get<ApplicationDetail>(`/api/applications/${applicationId}`),
    });
}

// The submissions the current user may see for the application.
export function useSubmissions(applicationId: string) {
    return useQuery({
        queryKey: submissionsQueryKey(applicationId),
        queryFn: () =>
            apiClient.get<Submission[]>(`/api/applications/${applicationId}/submissions`),
    });
}

// Refetches the application and its board (used after a move and by the 409 reload button).
export function useRefreshApplication(application: ApplicationDetail) {
    const queryClient = useQueryClient();
    return () =>
        Promise.all([
            queryClient.invalidateQueries({ queryKey: boardQueryKey(application.job.id) }),
            queryClient.invalidateQueries({ queryKey: applicationQueryKey(application.id) }),
            queryClient.invalidateQueries({ queryKey: submissionsQueryKey(application.id) }),
        ]);
}

// Moves the application using its current version; refreshes board and application on success.
export function useMoveApplication(application: ApplicationDetail) {
    const refresh = useRefreshApplication(application);
    return useMutation({
        mutationFn: (input: MoveInput) =>
            apiClient.post<unknown>(`/api/applications/${application.id}/moves`, {
                ...input,
                expected_version: application.version,
            }),
        onSuccess: refresh,
    });
}

// Saves the current user's submission for a stage form; refreshes the submissions list.
export function useSubmitForm(applicationId: string, stageKey: string) {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (data: Record<string, unknown>) =>
            apiClient.post<Submission>(`/api/applications/${applicationId}/submissions`, {
                stage_key: stageKey,
                data,
            }),
        onSuccess: () =>
            queryClient.invalidateQueries({ queryKey: submissionsQueryKey(applicationId) }),
    });
}
