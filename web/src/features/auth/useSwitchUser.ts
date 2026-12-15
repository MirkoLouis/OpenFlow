import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { ME_QUERY_KEY, login, logout, type Me } from "./authApi";

// Begins a session in the cache: drops everything the previous user fetched, then seeds me.
export function startSession(queryClient: QueryClient, me: Me): void {
    queryClient.clear();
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
        // Leave the shell first: clearing under a mounted observer would strand it on removed queries.
        await navigate("/login", { replace: true });
        // navigate resolves when the router state changes, before React commits the unmount.
        await new Promise((resolve) => setTimeout(resolve, 0));
        startSession(queryClient, me);
        await navigate(target, { replace: true });
    };
}
