// Returns the post-login target only when it is a same-origin relative path (open-redirect guard).
export function resolveNextPath(candidate: string | null): string {
    if (candidate === null) return "/";
    if (!candidate.startsWith("/")) return "/";
    // "//host" is protocol-relative and "/\host" is treated like it by browsers.
    if (candidate.startsWith("//") || candidate.startsWith("/\\")) return "/";
    return candidate;
}
