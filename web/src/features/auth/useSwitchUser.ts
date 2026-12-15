import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { ME_QUERY_KEY, login, logout, type Me } from "./authApi";

// Ends the old user's session in the cache without refetching anything: queries nobody observes
// go; the rest (me included) are silently cancelled and emptied, so mounted observers never
// show or re-create the old user's data.
export function forgetSession(queryClient: QueryClient): void {
    queryClient.removeQueries({ type: "inactive" });
    // Per-query reset, not resetQueries, which would refetch the active ones.
    for (const query of queryClient.getQueryCache().getAll()) query.reset();
}

// Begins a session in the cache: forgets the old user, sets the new me and refetches what is mounted.
export function startSession(queryClient: QueryClient, me: Me): void {
    forgetSession(queryClient);
    queryClient.setQueryData(ME_QUERY_KEY, me);
    void queryClient.refetchQueries({
        type: "active",
        predicate: (query) => query.queryKey[0] !== ME_QUERY_KEY[0],
    });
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
