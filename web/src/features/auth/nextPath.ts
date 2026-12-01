// ASCII control characters (C0 range and DEL).
// eslint-disable-next-line no-control-regex
const CONTROL_CHARACTERS = /[\x00-\x1f\x7f]/;

// Returns the post-login target only when it is a same-origin relative path (open-redirect guard).
export function resolveNextPath(candidate: string | null): string {
    if (candidate === null) return "/";
    if (!candidate.startsWith("/")) return "/";
    // "//host" is protocol-relative and "/\host" is treated like it by browsers.
    if (candidate.startsWith("//") || candidate.startsWith("/\\")) return "/";
    // Browsers strip tabs and newlines inside URLs, so "/\t/evil.com" would become "//evil.com".
    if (CONTROL_CHARACTERS.test(candidate)) return "/";
    return candidate;
}
