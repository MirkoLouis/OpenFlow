import { useQueryClient, type Query, type QueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { ME_QUERY_KEY, login, logout, type Me } from "./authApi";

// Ends the old user's session in the cache without refetching anything: queries nobody observes
// go; the rest (me included) are silently cancelled and emptied, so mounted observers never
// show or re-create the old user's data.
export function forgetSession(queryClient: QueryClient): void {
    queryClient.removeQueries({ type: "inactive", predicate: (query) => !survivesSession(query) });
    // Per-query reset, not resetQueries, which would refetch the active ones.
    for (const query of queryClient.getQueryCache().getAll()) {
        if (!survivesSession(query)) query.reset();
    }
}

// Queries about the app and not the user (meta.keepAcrossSessions) outlive a session change.
function survivesSession(query: Query): boolean {
    return query.meta?.keepAcrossSessions === true;
}

// Begins a session in the cache: forgets the old user, sets the new me and refetches what is mounted.
export function startSession(queryClient: QueryClient, me: Me): void {
    forgetSession(queryClient);
    queryClient.setQueryData(ME_QUERY_KEY, me);
    void queryClient.refetchQueries({
        type: "active",
        predicate: (query) => query.queryKey[0] !== ME_QUERY_KEY[0] && !survivesSession(query),
    });
}

// A switch failed after the old session ended: nobody is signed in now. The original error is
// the cause; a failure of the first logout is not wrapped, because then nothing changed.
export class SessionLostError extends Error {
    constructor(cause: unknown) {
        super("The session ended and the new one could not start.", { cause });
        this.name = "SessionLostError";
    }
}

// The account asks for a further step (a second factor or a new password), which a switch cannot do.
export class FurtherStepNeededError extends Error {
    constructor() {
        super("This account needs another step to sign in.");
        this.name = "FurtherStepNeededError";
    }
}

// Logs in and runs prepare; any failure here leaves nobody signed in and becomes a SessionLostError.
async function signInAndPrepare(
    credentials: { username: string; password: string },
    prepare?: () => Promise<void>,
): Promise<Me> {
    try {
        const result = await login(credentials.username, credentials.password);
        if (result.status !== "signed_in") throw new FurtherStepNeededError();
        await runPrepare(prepare);
        return result.me;
    } catch (error) {
        throw new SessionLostError(error);
    }
}

// Runs prepare after a login. If it fails, the server session already belongs to the new user
// while the page shows the old one, so log out again (best effort) and rethrow the original error.
async function runPrepare(prepare?: () => Promise<void>): Promise<void> {
    try {
        await prepare?.();
    } catch (error) {
        await logout().catch(() => undefined);
        throw error;
    }
}

// Switches between their logout and the new session; there is one cookie for the whole page.
let switchesRunning = 0;

// Whether a user switch is under way, during which refused requests are expected.
export function isSwitchingUser(): boolean {
    return switchesRunning > 0;
}

// Returns a function that signs in as another user and lands on target.
export function useSwitchUser() {
    const navigate = useNavigate();
    const queryClient = useQueryClient();

    return async (
        credentials: { username: string; password: string },
        target: string,
        prepare?: () => Promise<void>,
    ): Promise<void> => {
        switchesRunning += 1;
        try {
            await logout();
            const me = await signInAndPrepare(credentials, prepare);
            startSession(queryClient, me);
        } finally {
            switchesRunning -= 1;
        }
        await navigate(target, { replace: true });
    };
}
