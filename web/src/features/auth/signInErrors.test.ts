import { describe, expect, it } from "vitest";
import { ApiError } from "../../lib/apiClient";
import {
    describeCodeError,
    describePasswordError,
    formatRetryDelay,
    TIMED_OUT_MESSAGE,
} from "./signInErrors";

// An ApiError as the client builds it for a response.
function apiError(status: number, code: string, retryAfterSeconds?: number) {
    return new ApiError(status, code, "server text", null, { retryAfterSeconds });
}

describe("formatRetryDelay", () => {
    it.each([
        [1, " in 1 minute"],
        [60, " in 1 minute"],
        [61, " in 2 minutes"],
        [300, " in 5 minutes"],
        [299, " in 5 minutes"],
        [undefined, ""],
        [0, ""],
        [Number.NaN, ""],
    ])("%j seconds gives %j", (seconds, expected) => {
        expect(formatRetryDelay(seconds)).toBe(expected);
    });
});

describe("describeCodeError for a setup", () => {
    it("starts over when the setup has timed out", () => {
        expect(describeCodeError(apiError(409, "auth.mfa_enrollment_expired"))).toEqual({
            message: "The setup timed out or had too many wrong codes. Start again.",
            restart: true,
        });
    });
});

describe("describePasswordError", () => {
    it("names wrong credentials by code", () => {
        expect(describePasswordError(apiError(401, "auth.invalid_credentials"))).toBe(
            "Wrong username or password.",
        );
    });

    it("says to try later on any 429, with the time when known", () => {
        expect(describePasswordError(apiError(429, "http.too_many_requests"))).toBe(
            "Too many attempts. Try again later.",
        );
        expect(describePasswordError(apiError(429, "auth.too_many_attempts", 120))).toBe(
            "Too many attempts. Try again in 2 minutes.",
        );
    });

    it("does not call another 401 a wrong password", () => {
        expect(describePasswordError(apiError(401, "auth.not_authenticated"))).toBe(
            "Something went wrong. Please try again.",
        );
    });
});

describe("describeCodeError", () => {
    it("tells a wrong code apart from the others by code", () => {
        expect(describeCodeError(apiError(401, "auth.mfa_invalid_code"))).toEqual({
            message:
                "That code did not work. Check that your phone's clock is right, and try the newest code.",
            restart: false,
        });
    });

    it("sends an invalid challenge back to the password with the reason", () => {
        expect(describeCodeError(apiError(401, "auth.login_challenge_invalid"))).toEqual({
            message: TIMED_OUT_MESSAGE,
            restart: true,
        });
        expect(TIMED_OUT_MESSAGE).toBe("Your sign-in timed out. Enter your password again.");
    });

    it("says a locked account is locked, with minutes rounded up", () => {
        expect(describeCodeError(apiError(429, "auth.mfa_locked", 61))).toEqual({
            message: "Too many wrong codes. Try again in 2 minutes.",
            restart: false,
        });
        expect(describeCodeError(apiError(429, "auth.mfa_locked"))).toEqual({
            message: "Too many wrong codes. Try again later.",
            restart: false,
        });
    });

    it("treats a 429 from the password limiter as too many attempts", () => {
        expect(describeCodeError(apiError(429, "auth.too_many_attempts", 30)).message).toBe(
            "Too many attempts. Try again in 1 minute.",
        );
    });

    it("falls back to a generic message", () => {
        expect(describeCodeError(apiError(500, "auth.mfa_secret_unreadable"))).toEqual({
            message: "Something went wrong. Please try again.",
            restart: false,
        });
        expect(describeCodeError(new Error("x")).restart).toBe(false);
    });
});
