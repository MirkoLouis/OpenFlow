import { QueryClient } from "@tanstack/react-query";

// Creates a QueryClient; no automatic retries (screens offer an explicit Retry button) and a
// staleTime so components mounting the same query (RequireAuth, AppShell) share one request.
export function createQueryClient(): QueryClient {
    return new QueryClient({
        defaultOptions: {
            queries: { retry: false, refetchOnWindowFocus: false, staleTime: 30_000 },
        },
    });
}

export const queryClient = createQueryClient();
