import { useQuery } from "@tanstack/react-query";
import { ME_QUERY_KEY, fetchMe } from "./authApi";

// The current session: Me when logged in, null on 401, a query error otherwise.
export function useMe() {
    return useQuery({ queryKey: ME_QUERY_KEY, queryFn: fetchMe });
}
