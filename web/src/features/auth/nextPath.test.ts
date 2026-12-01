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
        "javascript:alert(1)",
        "jobs",
        "",
        null,
    ])("rejects %s", (candidate) => {
        expect(resolveNextPath(candidate)).toBe("/");
    });
});
