import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../../lib/apiClient";
import type { QuerySwitches } from "../../lib/queryOptions";

// Mirrors server NotificationOut; link is an app route.
export interface NotificationItem {
    id: string;
    kind: string;
    title: string;
    body: string;
    link: string;
    read_at: string | null;
    created_at: string;
}

// Mirrors server NotificationListOut: the newest items, with the unread count over all of them.
export interface NotificationList {
    items: NotificationItem[];
    unread_count: number;
}

const NOTIFICATIONS_KEY = ["notifications"] as const;
const REFETCH_INTERVAL_MS = 30_000;

// The caller's notifications, polled because the worker creates them in the background.
export function useNotifications(switches: QuerySwitches = {}) {
    return useQuery({
        queryKey: NOTIFICATIONS_KEY,
        queryFn: () => apiClient.get<NotificationList>("/api/notifications"),
        enabled: switches.enabled ?? true,
        refetchInterval: switches.refetchInterval ?? REFETCH_INTERVAL_MS,
        // "always": the default staleTime would skip a focus within 30 seconds of the last fetch.
        refetchOnWindowFocus: "always",
    });
}

// Marks one notification read and refreshes the list.
export function useMarkRead() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (id: string) => apiClient.post<void>(`/api/notifications/${id}/read`),
        onSuccess: () => queryClient.invalidateQueries({ queryKey: NOTIFICATIONS_KEY }),
    });
}

// Marks everything up to the newest seen notification read; later arrivals stay unread.
export function useMarkAllRead() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (upTo: string) =>
            apiClient.post<void>("/api/notifications/read-all", { up_to: upTo }),
        onSuccess: () => queryClient.invalidateQueries({ queryKey: NOTIFICATIONS_KEY }),
    });
}
