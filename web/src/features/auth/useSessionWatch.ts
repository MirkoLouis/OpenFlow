import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { apiClient, subscribeToResponses } from "../../lib/apiClient";
import { ERROR_CODES } from "../../lib/apiErrors";
import { recheckSession } from "./useMe";
import { isSwitchingUser } from "./useSwitchUser";

// How long an open page that sends nothing may outlive its session.
const CHECK_INTERVAL_MS = 5_000;

// Asks whether the session still exists; the listener below deals with the answer.
function probeSession(): void {
    // A hidden tab waits until it is looked at again.
    if (document.visibilityState === "hidden") return;
    // Not through the me query: a request that crossed a new token would sign the page out.
    void apiClient.get("/api/auth/me").catch(() => undefined);
}

// While mounted, notices that the session ended (by an admin, or in another tab) and lets
// RequireAuth lead to the sign-in page.
export function useSessionWatch(): void {
    const queryClient = useQueryClient();

    // Any refused request counts, whichever page sent it.
    useEffect(
        () =>
            subscribeToResponses(({ code }) => {
                if (code !== ERROR_CODES.authNotAuthenticated) return;
                // A switch is signed out on purpose between its logout and its login.
                if (isSwitchingUser()) return;
                // Asked again, because the cookie may have a new token by now.
                void recheckSession(queryClient);
            }),
        [queryClient],
    );

    // Finds out without a click: regularly, and at once when the user comes back.
    useEffect(() => {
        const timer = setInterval(probeSession, CHECK_INTERVAL_MS);
        window.addEventListener("focus", probeSession);
        document.addEventListener("visibilitychange", probeSession);
        return () => {
            clearInterval(timer);
            window.removeEventListener("focus", probeSession);
            document.removeEventListener("visibilitychange", probeSession);
        };
    }, []);
}
