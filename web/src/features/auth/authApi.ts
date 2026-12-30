import { z } from "zod";
import { ApiError, apiClient } from "../../lib/apiClient";
import { ERROR_CODES } from "../../lib/apiErrors";

// Mirrors server MeResponse (server/openflow/schemas/auth.py); types derive from it.
export const meSchema = z.object({
    user: z.object({ id: z.string(), username: z.string(), display_name: z.string() }),
    org: z.object({ id: z.string(), name: z.string(), slug: z.string() }),
    roles: z.array(z.string()),
    permissions: z.record(z.string(), z.string()),
});

export type Me = z.infer<typeof meSchema>;

export const ME_QUERY_KEY = ["me"] as const;

// Parses a /me style payload, turning a shape mismatch into an ApiError.
function parseMe(payload: unknown): Me {
    return parseWith(meSchema, payload);
}

// Loads the current user; a 401 means nobody is logged in, reported as null.
export async function fetchMe(): Promise<Me | null> {
    try {
        return parseMe(await apiClient.get<unknown>("/api/auth/me"));
    } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
    }
}

// The QR source must be an image data URI, so server text can never become anything else in an <img>.
export const qrDataUriSchema = z.string().regex(/^data:image\/(svg\+xml|png)[;,]/);

// Mirrors server PASSWORD_MIN_LENGTH (server/openflow/core/security.py).
export const PASSWORD_MIN_LENGTH = 8;
// Mirrors server NewPasswordRequest's max_length (server/openflow/schemas/auth.py).
export const PASSWORD_MAX_LENGTH = 1024;

// Mirrors server LoginResponse (server/openflow/schemas/auth.py).
const signInResultSchema = z.discriminatedUnion("status", [
    z.object({ status: z.literal("signed_in"), me: meSchema }),
    z.object({ status: z.literal("mfa_code") }),
    z.object({
        status: z.literal("mfa_setup"),
        secret: z.string(),
        qr_data_uri: qrDataUriSchema,
    }),
    z.object({ status: z.literal("new_password") }),
    z.object({ status: z.literal("mfa_choice") }),
]);

export type SignInResult =
    | { status: "signed_in"; me: Me }
    | { status: "mfa_code" }
    | { status: "mfa_setup"; secret: string; qr_data_uri: string }
    | { status: "new_password" }
    | { status: "mfa_choice" };

const setupResultSchema = z.object({ me: meSchema, recovery_codes: z.array(z.string()) });

// Turns a response that does not match its schema into an ApiError.
export function parseWith<T>(schema: z.ZodType<T>, payload: unknown): T {
    const parsed = schema.safeParse(payload);
    if (parsed.success) return parsed.data;
    throw new ApiError(200, ERROR_CODES.unknown, "Unexpected response from the server.");
}

// Logs in with username and password: a session, or the second step the account needs.
export async function login(username: string, password: string): Promise<SignInResult> {
    const payload = await apiClient.post<unknown>("/api/auth/login", { username, password });
    return parseWith(signInResultSchema, payload);
}

// Replaces the temporary password of the pending sign-in; answers like login.
export async function chooseNewPassword(password: string): Promise<SignInResult> {
    const payload = await apiClient.post<unknown>("/api/auth/new-password", {
        new_password: password,
    });
    return parseWith(signInResultSchema, payload);
}

// Answers whether the first owner's own account requires MFA; answers like login.
export async function chooseMfa(required: boolean): Promise<SignInResult> {
    const payload = await apiClient.post<unknown>("/api/auth/mfa-choice", { required });
    return parseWith(signInResultSchema, payload);
}

// Sends an authenticator or recovery code for the pending sign-in; the server sets the session cookie.
export async function verifyMfaCode(code: string): Promise<Me> {
    return parseMe(await apiClient.post<unknown>("/api/auth/mfa/verify", { code }));
}

// Confirms a new authenticator with its first code; the session starts and recovery codes come once.
export async function confirmMfaSetup(code: string): Promise<{ me: Me; recovery_codes: string[] }> {
    const payload = await apiClient.post<unknown>("/api/auth/mfa/setup", { code });
    return parseWith(setupResultSchema, payload);
}

// Ends the session; the server clears the cookie. A 401 means the session is already gone,
// which is the state logout wants, so it counts as success.
export async function logout(): Promise<void> {
    try {
        await apiClient.post<void>("/api/auth/logout");
    } catch (error) {
        if (error instanceof ApiError && error.status === 401) return;
        throw error;
    }
}
