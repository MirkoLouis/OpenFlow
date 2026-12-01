import { z } from "zod";

// Error body shape returned by the backend: {"error": {code, message, details}}.
const errorBodySchema = z.object({
    error: z.object({
        code: z.string(),
        message: z.string(),
        details: z.unknown().nullish(),
    }),
});

export type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

// Failure of an API call: HTTP status (0 when the network failed) plus the server error fields.
export class ApiError extends Error {
    readonly status: number;
    readonly code: string;
    readonly details: unknown;

    constructor(status: number, code: string, message: string, details: unknown = null) {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.code = code;
        this.details = details;
    }
}

// Reads the response body as JSON; returns undefined when it is empty or not JSON.
async function readJsonBody(response: Response): Promise<unknown> {
    const text = await response.text();
    if (text === "") return undefined;
    try {
        return JSON.parse(text);
    } catch {
        return undefined;
    }
}

// Converts a non-2xx response into an ApiError, falling back to unknown_error.
async function toApiError(response: Response): Promise<ApiError> {
    const parsed = errorBodySchema.safeParse(await readJsonBody(response));
    if (!parsed.success) {
        return new ApiError(
            response.status,
            "unknown_error",
            `Request failed (${response.status})`,
        );
    }
    const { code, message, details } = parsed.data.error;
    return new ApiError(response.status, code, message, details ?? null);
}

// Builds the fetch options: cookies always, JSON content type only when there is a body.
function buildRequestInit(method: HttpMethod, body: unknown): RequestInit {
    const headers: Record<string, string> = { Accept: "application/json" };
    const init: RequestInit = { method, credentials: "include", headers };
    if (body === undefined) return init;
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
    return init;
}

// The single fetch call site of the app; resolves to parsed JSON (undefined on 204).
async function request<T>(method: HttpMethod, path: string, body?: unknown): Promise<T> {
    let response: Response;
    try {
        response = await fetch(path, buildRequestInit(method, body));
    } catch {
        throw new ApiError(0, "network_error", "Could not reach the server.");
    }
    if (!response.ok) throw await toApiError(response);
    if (response.status === 204) return undefined as T;
    return (await readJsonBody(response)) as T;
}

export const apiClient = {
    request,
    get: <T>(path: string) => request<T>("GET", path),
    post: <T>(path: string, body?: unknown) => request<T>("POST", path, body),
    put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
    patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body),
    del: <T>(path: string) => request<T>("DELETE", path),
};
