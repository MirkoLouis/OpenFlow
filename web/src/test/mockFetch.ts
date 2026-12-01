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

// Stubs global fetch so every call rejects, as when the network is down.
export function mockFetchNetworkFailure() {
    const spy = vi.fn(async () => {
        throw new TypeError("Failed to fetch");
    });
    vi.stubGlobal("fetch", spy);
    return spy;
}
