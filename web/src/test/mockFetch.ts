import { vi } from "vitest";

// One scripted fetch reply: a status with an optional JSON body (or raw text).
export interface MockReply {
    status: number;
    body?: unknown;
    rawText?: string;
}

// Stubs global fetch with replies returned in order (the last one repeats); returns the spy.
export function mockFetch(...replies: MockReply[]) {
    let callIndex = 0;
    const spy = vi.fn(async () => {
        const reply = replies[Math.min(callIndex, replies.length - 1)];
        callIndex += 1;
        if (!reply) throw new Error("mockFetch needs at least one reply");
        const text = reply.rawText ?? (reply.body === undefined ? "" : JSON.stringify(reply.body));
        const hasBody = reply.status !== 204 && text !== "";
        return new Response(hasBody ? text : null, { status: reply.status });
    });
    vi.stubGlobal("fetch", spy);
    return spy;
}

// Stubs global fetch by "METHOD /path" key (query string ignored); unknown routes answer 404.
// A route may hold one reply or a list consumed in order (the last one repeats).
export function mockFetchRoutes(routes: Record<string, MockReply | MockReply[]>) {
    const counters: Record<string, number> = {};
    const spy = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input).split("?")[0];
        const key = `${init?.method ?? "GET"} ${path}`;
        const entry = routes[key];
        if (!entry) return new Response(null, { status: 404 });
        const replies = Array.isArray(entry) ? entry : [entry];
        const index = Math.min(counters[key] ?? 0, replies.length - 1);
        counters[key] = (counters[key] ?? 0) + 1;
        const reply = replies[index];
        if (!reply) throw new Error(`mockFetchRoutes: empty reply list for ${key}`);
        const text = reply.rawText ?? (reply.body === undefined ? "" : JSON.stringify(reply.body));
        return new Response(reply.status !== 204 && text !== "" ? text : null, {
            status: reply.status,
        });
    });
    vi.stubGlobal("fetch", spy);
    return spy;
}

// Stubs global fetch so every call rejects, as when the network is down.
export function mockFetchNetworkFailure() {
    const spy = vi.fn(async () => {
        throw new TypeError("Failed to fetch");
    });
    vi.stubGlobal("fetch", spy);
    return spy;
}
