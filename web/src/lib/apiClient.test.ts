import { describe, expect, it, vi } from "vitest";
import { mockFetch, mockFetchNetworkFailure } from "../test/mockFetch";
import { ApiError, apiClient, subscribeToResponses, type ObservedResponse } from "./apiClient";

describe("apiClient", () => {
    it("throws ApiError with server error shape", async () => {
        mockFetch({
            status: 422,
            body: {
                error: {
                    code: "move.gate_failed",
                    message: "Gate failed",
                    details: { reasons: ["x"] },
                },
            },
        });
        const failure = apiClient.post("/api/x", {});
        await expect(failure).rejects.toBeInstanceOf(ApiError);
        await expect(failure).rejects.toMatchObject({
            status: 422,
            code: "move.gate_failed",
            message: "Gate failed",
            details: { reasons: ["x"] },
        });
    });

    it.each([
        ["300", 300],
        [" 45 ", 45],
        ["0", undefined],
        ["soon", undefined],
        ["-5", undefined],
        ["1.5", undefined],
        [null, undefined],
    ])("reads Retry-After %j as %j seconds", async (header, expected) => {
        vi.stubGlobal(
            "fetch",
            vi.fn(
                async () =>
                    new Response(
                        JSON.stringify({ error: { code: "x.y", message: "m", details: null } }),
                        { status: 429, headers: header === null ? {} : { "Retry-After": header } },
                    ),
            ),
        );
        await expect(apiClient.post("/api/x", {})).rejects.toMatchObject({
            status: 429,
            retryAfterSeconds: expected,
        });
    });

    it("getBytes returns the body and throws ApiError on 401", async () => {
        mockFetch({ status: 200, rawText: "abc" });
        const bytes = await apiClient.getBytes("/api/documents/d-1/download");
        expect(Array.from(bytes)).toEqual([97, 98, 99]);
        mockFetch({
            status: 401,
            body: { error: { code: "auth.not_authenticated", message: "Sign in", details: null } },
        });
        await expect(apiClient.getBytes("/api/documents/d-1/download")).rejects.toMatchObject({
            status: 401,
            code: "auth.not_authenticated",
        });
        mockFetchNetworkFailure();
        await expect(apiClient.getBytes("/x")).rejects.toMatchObject({ code: "network_error" });
    });

    it("parses kind, retryable, origin and request id from the envelope", async () => {
        mockFetch({
            status: 503,
            body: {
                error: {
                    code: "dependency.database_unavailable",
                    message: "Database unavailable",
                    details: null,
                    kind: "dependency",
                    retryable: true,
                    origin: { module: "core.db", function: null },
                    request_id: "req-1",
                },
            },
        });
        await expect(apiClient.get("/api/x")).rejects.toMatchObject({
            status: 503,
            code: "dependency.database_unavailable",
            kind: "dependency",
            retryable: true,
            origin: { module: "core.db", function: null },
            requestId: "req-1",
        });
    });

    it("keeps the real code when request_id and origin are null", async () => {
        mockFetch({
            status: 409,
            body: {
                error: {
                    code: "move.version_conflict",
                    message: "Stale",
                    details: null,
                    kind: "conflict",
                    retryable: false,
                    origin: null,
                    request_id: null,
                },
            },
        });
        const failure = await apiClient.get("/api/x").catch((error: unknown) => error);
        expect(failure).toBeInstanceOf(ApiError);
        expect((failure as ApiError).code).toBe("move.version_conflict");
        expect((failure as ApiError).requestId).toBeUndefined();
        expect((failure as ApiError).origin).toBeUndefined();
    });

    it("parses an older envelope without the extended fields", async () => {
        mockFetch({
            status: 404,
            body: { error: { code: "resource.not_found", message: "nope", details: null } },
        });
        const failure = await apiClient.get("/api/x").catch((error: unknown) => error);
        expect(failure).toBeInstanceOf(ApiError);
        expect((failure as ApiError).kind).toBeUndefined();
        expect((failure as ApiError).requestId).toBeUndefined();
    });

    it("sends credentials include and JSON headers", async () => {
        const spy = mockFetch({ status: 200, body: { ok: true } });
        await apiClient.post("/api/x", { a: 1 });
        const [path, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
        expect(path).toBe("/api/x");
        expect(init.credentials).toBe("include");
        expect(init.method).toBe("POST");
        expect(init.body).toBe(JSON.stringify({ a: 1 }));
        const headers = new Headers(init.headers);
        expect(headers.get("Content-Type")).toBe("application/json");
        expect(headers.get("Accept")).toBe("application/json");
    });

    it("omits Content-Type when there is no body", async () => {
        const spy = mockFetch({ status: 200, body: {} });
        await apiClient.get("/api/x");
        const [, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
        expect(new Headers(init.headers).has("Content-Type")).toBe(false);
        expect(init.body).toBeUndefined();
    });

    it("returns undefined for 204 responses", async () => {
        mockFetch({ status: 204 });
        await expect(apiClient.del("/api/x")).resolves.toBeUndefined();
    });

    it("maps a non-JSON error body to unknown_error", async () => {
        mockFetch({ status: 502, rawText: "<html>Bad gateway</html>" });
        await expect(apiClient.get("/api/x")).rejects.toMatchObject({
            status: 502,
            code: "unknown_error",
        });
    });

    it("maps a shape-less JSON error body to unknown_error", async () => {
        mockFetch({ status: 500, body: { detail: "boom" } });
        await expect(apiClient.get("/api/x")).rejects.toMatchObject({
            status: 500,
            code: "unknown_error",
        });
    });

    it("maps a fetch rejection to network_error with status 0", async () => {
        mockFetchNetworkFailure();
        await expect(apiClient.get("/api/x")).rejects.toMatchObject({
            status: 0,
            code: "network_error",
        });
    });
});

describe("subscribeToResponses", () => {
    it("reports a 200 GET with its path including the query string", async () => {
        mockFetch({ status: 200, body: { ok: true } });
        const seen: ObservedResponse[] = [];
        const unsubscribe = subscribeToResponses((response) => seen.push(response));
        await apiClient.get("/api/jobs?x=1");
        unsubscribe();
        expect(seen).toEqual([{ method: "GET", path: "/api/jobs?x=1", status: 200, code: null }]);
    });

    it("reports the error code of a refused request and still throws", async () => {
        mockFetch({
            status: 422,
            body: { error: { code: "move.gate_failed", message: "Gate", details: null } },
        });
        const seen: ObservedResponse[] = [];
        const unsubscribe = subscribeToResponses((response) => seen.push(response));
        await expect(apiClient.post("/api/x", {})).rejects.toMatchObject({
            code: "move.gate_failed",
        });
        unsubscribe();
        expect(seen).toEqual([
            { method: "POST", path: "/api/x", status: 422, code: "move.gate_failed" },
        ]);
    });

    it("reports nothing after unsubscribing", async () => {
        mockFetch({ status: 200, body: {} });
        const listener = vi.fn();
        subscribeToResponses(listener)();
        await apiClient.get("/api/x");
        expect(listener).not.toHaveBeenCalled();
    });

    it("reports nothing for a network failure", async () => {
        mockFetchNetworkFailure();
        const listener = vi.fn();
        const unsubscribe = subscribeToResponses(listener);
        await expect(apiClient.get("/api/x")).rejects.toMatchObject({ code: "network_error" });
        unsubscribe();
        expect(listener).not.toHaveBeenCalled();
    });

    it("does not break the request when a listener throws", async () => {
        mockFetch({ status: 200, body: { value: 1 } });
        const later = vi.fn();
        const unsubscribeBroken = subscribeToResponses(() => {
            throw new Error("broken listener");
        });
        const unsubscribeLater = subscribeToResponses(later);
        await expect(apiClient.get("/api/x")).resolves.toEqual({ value: 1 });
        unsubscribeBroken();
        unsubscribeLater();
        expect(later).toHaveBeenCalledOnce();
    });
});
