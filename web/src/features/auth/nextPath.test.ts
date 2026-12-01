import { describe, expect, it } from "vitest";
import { resolveNextPath } from "./nextPath";

describe("resolveNextPath", () => {
    it("accepts same-origin relative paths", () => {
        expect(resolveNextPath("/jobs?x=1")).toBe("/jobs?x=1");
    });

    it.each([
        "//evil.com",
        "https://evil.com",
        "/\\evil.com",
        "/\t/evil.com",
        "/\n/evil.com",
        "/\r/evil.com",
        "/jobs\x00",
        "/jobs\x7f",
        "javascript:alert(1)",
        "jobs",
        "",
        null,
    ])("rejects %s", (candidate) => {
        expect(resolveNextPath(candidate)).toBe("/");
    });
});
