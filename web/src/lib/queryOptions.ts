// Optional switches a caller (the tour) may put on a shared query hook; no value keeps the hook's own default.
export interface QuerySwitches {
    enabled?: boolean;
    refetchInterval?: number;
}
