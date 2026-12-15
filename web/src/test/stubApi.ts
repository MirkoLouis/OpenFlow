import { vi } from "vitest";

export type Reply = { status: number; body?: unknown; headers?: Record<string, string> };
export type RequestLog = { key: string; body: unknown }[];

// An error answer in the server's shape.
export const errorReply = (
    status: number,
    code: string,
    headers?: Record<string, string>,
): Reply => ({
    status,
    body: { error: { code, message: "server text", details: null } },
    headers,
});

// Stubs fetch by "METHOD /path"; replies (or promises of them) are consumed in order, the last
// repeats, and unknown routes answer 404. Returns the log of requests with their JSON bodies.
export function stubApi(routes: Record<string, (Reply | Promise<Reply>)[]>): RequestLog {
    const counters: Record<string, number> = {};
    const log: RequestLog = [];
    vi.stubGlobal(
        "fetch",
        vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
            const key = `${init?.method ?? "GET"} ${String(input).split("?")[0]}`;
            log.push({ key, body: typeof init?.body === "string" ? JSON.parse(init.body) : null });
            const replies = routes[key];
            if (!replies) return new Response(null, { status: 404 });
            const index = Math.min(counters[key] ?? 0, replies.length - 1);
            counters[key] = (counters[key] ?? 0) + 1;
            const reply = await replies[index];
            if (!reply) return new Response(null, { status: 404 });
            const text = reply.body === undefined ? null : JSON.stringify(reply.body);
            return new Response(text, { status: reply.status, headers: reply.headers });
        }),
    );
    return log;
}

// How often a route was called.
export const count = (log: RequestLog, key: string) =>
    log.filter((entry) => entry.key === key).length;
