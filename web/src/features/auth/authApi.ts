import { z } from "zod";
import { ApiError, apiClient } from "../../lib/apiClient";
import { ERROR_CODES } from "../../lib/apiErrors";

// Mirrors server MeResponse (server/openflow/schemas/auth.py); types derive from it.
export const meSchema = z.object({
    user: z.object({ id: z.string(), email: z.string(), display_name: z.string() }),
    org: z.object({ id: z.string(), name: z.string(), slug: z.string() }),
    roles: z.array(z.string()),
    permissions: z.record(z.string(), z.string()),
});

export type Me = z.infer<typeof meSchema>;

export const ME_QUERY_KEY = ["me"] as const;

// Parses a /me style payload, turning a shape mismatch into an ApiError.
function parseMe(payload: unknown): Me {
    const parsed = meSchema.safeParse(payload);
    if (parsed.success) return parsed.data;
    throw new ApiError(200, ERROR_CODES.unknown, "Unexpected response from the server.");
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

// Logs in with email and password; the server sets the session cookie.
export async function login(email: string, password: string): Promise<Me> {
    return parseMe(await apiClient.post<unknown>("/api/auth/login", { email, password }));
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
