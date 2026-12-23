import type { QueryClient } from "@tanstack/react-query";
import { ME_QUERY_KEY } from "../auth/authApi";
import { USERS_KEY, type ManagedUser } from "./usersApi";

// Shows a known change at once, so that a failed reload does not make it look undone.
export function updateCachedUser(
    queryClient: QueryClient,
    userId: string,
    changes: Partial<ManagedUser>,
): void {
    queryClient.setQueryData<ManagedUser[]>(USERS_KEY, (users) =>
        users?.map((user) => (user.id === userId ? { ...user, ...changes } : user)),
    );
}

// Loads the list again after a change, and one's own data when the change was to oneself.
export function refreshUsers(queryClient: QueryClient, changedSelf = false): void {
    void queryClient.invalidateQueries({ queryKey: USERS_KEY });
    if (changedSelf) void queryClient.invalidateQueries({ queryKey: ME_QUERY_KEY });
}
