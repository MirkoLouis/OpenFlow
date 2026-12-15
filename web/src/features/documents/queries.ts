import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../../lib/apiClient";
import type { QuerySwitches } from "../../lib/queryOptions";

// Mirrors server DocumentOut. preview_url is null for media types the app cannot preview.
export interface DocumentItem {
    id: string;
    application_id: string;
    template_key: string;
    media_type: string;
    size: number;
    created_at: string;
    download_url: string;
    preview_url: string | null;
}

export const documentsQueryKey = (applicationId: string) =>
    ["application", applicationId, "documents"] as const;

// Generated documents of one application. Polled because the worker produces them after a move.
export function useApplicationDocuments(
    applicationId: string,
    enabled: boolean,
    switches: QuerySwitches = {},
) {
    return useQuery({
        queryKey: documentsQueryKey(applicationId),
        queryFn: () =>
            apiClient.get<DocumentItem[]>(`/api/applications/${applicationId}/documents`),
        enabled: enabled && (switches.enabled ?? true),
        refetchOnWindowFocus: true,
        refetchInterval: switches.refetchInterval ?? 10_000,
    });
}
