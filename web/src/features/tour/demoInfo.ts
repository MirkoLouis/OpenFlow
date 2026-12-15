import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { apiClient } from "../../lib/apiClient";

// What GET /api/demo answers: the sample password and where the local inbox is.
export interface DemoInfo {
    password: string;
    inbox_url: string;
}

const DEMO_QUERY_KEY = ["demo"] as const;

// The inbox address becomes a link, so only http and https are accepted.
const demoInfoSchema = z.object({
    password: z.string().min(1),
    inbox_url: z.string().refine((value) => /^https?:\/\//.test(value)),
});

// Asks the server whether the tour is on; any failure means "no tour", never an error.
async function fetchDemoInfo(): Promise<DemoInfo | null> {
    try {
        const parsed = demoInfoSchema.safeParse(await apiClient.get<unknown>("/api/demo"));
        return parsed.success ? parsed.data : null;
    } catch {
        // 404 is the normal case (tour off); anything else is treated the same, quietly.
        return null;
    }
}

// The tour settings; null while loading, when the tour is off and when the question failed.
export function useDemoInfo(): DemoInfo | null {
    const query = useQuery({
        queryKey: DEMO_QUERY_KEY,
        queryFn: fetchDemoInfo,
        staleTime: Infinity,
        // About the server, not the user: a login switch must not blank the panel.
        meta: { keepAcrossSessions: true },
        // About the server, not the user: a login switch must not blank the panel.
    });
    return query.data ?? null;
}
