import { describe, expect, it } from "vitest";
import { ApiError } from "./apiClient";
import { ERROR_CODES, errorMessage, hasErrorCode } from "./apiErrors";

describe("apiErrors", () => {
    it("unknown code falls back to message", () => {
        const error = new ApiError(400, "x.unknown", "Server says no");
        expect(errorMessage(error, "fallback")).toBe("Server says no");
    });

    it("uses the fallback for non-API errors and client-side unknown errors", () => {
        expect(errorMessage(new Error("boom"), "fallback")).toBe("fallback");
        const unknown = new ApiError(500, ERROR_CODES.unknown, "Request failed (500)");
        expect(errorMessage(unknown, "fallback")).toBe("fallback");
    });

    it("hasErrorCode matches on the code", () => {
        const error = new ApiError(422, "move.gate_failed", "Gate failed");
        expect(hasErrorCode(error, ERROR_CODES.moveGateFailed)).toBe(true);
        expect(hasErrorCode(error, ERROR_CODES.moveVersionConflict)).toBe(false);
    });
});
