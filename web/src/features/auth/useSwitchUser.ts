import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { ME_QUERY_KEY, login, logout, type Me } from "./authApi";

// Begins a session in the cache: nothing the previous user fetched survives, and me is the new user.
export function startSession(queryClient: QueryClient, me: Me): void {
    // Queries nobody observes can simply go.
    queryClient.removeQueries({ type: "inactive" });
    // Mounted observers keep their query: reset silently cancels an in-flight fetch (so a late
    // answer for the old user is dropped), empties the data and refetches the active ones.
    void queryClient.resetQueries({ predicate: (query) => query.queryKey[0] !== ME_QUERY_KEY[0] });
    // Cancel is synchronous and reverts to the pre-fetch state, so the set below is the last write.
    void queryClient.cancelQueries({ queryKey: ME_QUERY_KEY });
    queryClient.setQueryData(ME_QUERY_KEY, me);
}

// Returns a function that signs in as another user and lands on target.
export function useSwitchUser() {
    const navigate = useNavigate();
    const queryClient = useQueryClient();

    return async (
        credentials: { email: string; password: string },
        target: string,
        prepare?: () => Promise<void>,
    ): Promise<void> => {
        await logout();
        const me = await login(credentials.email, credentials.password);
        await prepare?.();
        startSession(queryClient, me);
        await navigate(target, { replace: true });
    };
}
