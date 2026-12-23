import { useQuery, type QueryClient } from "@tanstack/react-query";
import { ME_QUERY_KEY, fetchMe } from "./authApi";

// Asks again who is signed in, after a request found the session's token invalid. False means
// nobody is, and the shell leads to the sign-in page.
export async function recheckSession(queryClient: QueryClient): Promise<boolean> {
    // Several refused requests share one check that is already running.
    await queryClient.invalidateQueries({ queryKey: ME_QUERY_KEY }, { cancelRefetch: false });
    return Boolean(queryClient.getQueryData(ME_QUERY_KEY));
}

// The current session: Me when logged in, null on 401, a query error otherwise.
export function useMe() {
    return useQuery({ queryKey: ME_QUERY_KEY, queryFn: fetchMe });
}
