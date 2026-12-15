import { z } from "zod";
import { ERROR_CODES } from "./errorCodes";

// Where on the server an error was raised (function is null when hidden).
export interface ErrorOrigin {
    module: string;
    function: string | null;
}

// Error body shape returned by the backend. The extended fields are nullish so an older
// server that only sends {code, message, details} (or a null request_id) still parses.
const errorBodySchema = z.object({
    error: z.object({
        code: z.string(),
        message: z.string(),
        details: z.unknown().nullish(),
        kind: z.string().nullish(),
        retryable: z.boolean().nullish(),
        origin: z.object({ module: z.string(), function: z.string().nullable() }).nullish(),
        request_id: z.string().nullish(),
    }),
});

// Optional taxonomy fields carried by an ApiError.
export interface ApiErrorExtras {
    kind?: string;
    retryable?: boolean;
    origin?: ErrorOrigin;
    requestId?: string;
    retryAfterSeconds?: number;
}

export type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

// Failure of an API call: HTTP status (0 when the network failed) plus the server error fields.
export class ApiError extends Error {
    readonly status: number;
    readonly code: string;
    readonly details: unknown;
    readonly kind?: string;
    readonly retryable?: boolean;
    readonly origin?: ErrorOrigin;
    readonly requestId?: string;
    // Seconds from a Retry-After header; absent when the header is missing or not whole seconds.
    readonly retryAfterSeconds?: number;

    constructor(
        status: number,
        code: string,
        message: string,
        details: unknown = null,
        extras: ApiErrorExtras = {},
    ) {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.code = code;
        this.details = details;
        this.kind = extras.kind;
        this.retryable = extras.retryable;
        this.origin = extras.origin;
        this.requestId = extras.requestId;
        this.retryAfterSeconds = extras.retryAfterSeconds;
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

// Reads Retry-After as a positive whole number of seconds; the HTTP-date form is not used here.
function readRetryAfter(response: Response): number | undefined {
    const value = response.headers.get("Retry-After")?.trim();
    if (value === undefined || !/^\d+$/.test(value)) return undefined;
    const seconds = Number(value);
    return seconds > 0 ? seconds : undefined;
}

// Converts a non-2xx response into an ApiError, falling back to the client-side unknown code.
async function toApiError(response: Response): Promise<ApiError> {
    const parsed = errorBodySchema.safeParse(await readJsonBody(response));
    const retryAfterSeconds = readRetryAfter(response);
    if (!parsed.success) {
        return new ApiError(
            response.status,
            ERROR_CODES.unknown,
            `Request failed (${response.status})`,
            null,
            { retryAfterSeconds },
        );
    }
    const { code, message, details, kind, retryable, origin, request_id } = parsed.data.error;
    return new ApiError(response.status, code, message, details ?? null, {
        kind: kind ?? undefined,
        retryable: retryable ?? undefined,
        origin: origin ?? undefined,
        requestId: request_id ?? undefined,
        retryAfterSeconds,
    });
}

// Builds the fetch options: cookies always, JSON content type only when there is a body.
function buildRequestInit(method: HttpMethod, body: unknown, accept: string): RequestInit {
    const headers: Record<string, string> = { Accept: accept };
    const init: RequestInit = { method, credentials: "include", headers };
    if (body === undefined) return init;
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
    return init;
}

// An answered request as reported to listeners; code is the server error code or null.
export interface ObservedResponse {
    method: HttpMethod;
    path: string;
    status: number;
    code: string | null;
}

const responseListeners = new Set<(response: ObservedResponse) => void>();

// Tells a listener about every answered request (not network failures); returns the unsubscribe.
export function subscribeToResponses(listener: (response: ObservedResponse) => void): () => void {
    responseListeners.add(listener);
    return () => {
        responseListeners.delete(listener);
    };
}

// Notifies listeners; one that throws must neither break the request nor the other listeners.
function notifyListeners(response: ObservedResponse): void {
    for (const listener of [...responseListeners]) {
        try {
            listener(response);
        } catch {
            // A broken observer is its own problem.
        }
    }
}

// The single fetch call site of the app; resolves to the 2xx response, throws ApiError otherwise.
async function send(
    method: HttpMethod,
    path: string,
    body: unknown,
    accept: string,
): Promise<Response> {
    let response: Response;
    try {
        response = await fetch(path, buildRequestInit(method, body, accept));
    } catch {
        throw new ApiError(0, ERROR_CODES.network, "Could not reach the server.");
    }
    if (!response.ok) {
        const error = await toApiError(response);
        notifyListeners({ method, path, status: response.status, code: error.code });
        throw error;
    }
    notifyListeners({ method, path, status: response.status, code: null });
    return response;
}

// Resolves to parsed JSON (undefined on 204).
async function request<T>(method: HttpMethod, path: string, body?: unknown): Promise<T> {
    const response = await send(method, path, body, "application/json");
    if (response.status === 204) return undefined as T;
    return (await readJsonBody(response)) as T;
}

// GETs a binary body (e.g. a PDF) as bytes, with the same cookies and error handling.
async function getBytes(path: string): Promise<Uint8Array> {
    const response = await send("GET", path, undefined, "*/*");
    return new Uint8Array(await response.arrayBuffer());
}

export const apiClient = {
    request,
    getBytes,
    get: <T>(path: string) => request<T>("GET", path),
    post: <T>(path: string, body?: unknown) => request<T>("POST", path, body),
    put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
    patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body),
    del: <T>(path: string) => request<T>("DELETE", path),
};
