import { describe, expect, it } from "vitest";
import { combineGrants } from "./userForm";

describe("combineGrants", () => {
    it("is empty without roles", () => {
        expect(combineGrants([])).toEqual({});
    });

    it.each([
        ["own", "assigned", "assigned"],
        ["own", "all", "all"],
        ["assigned", "all", "all"],
    ] as const)("keeps the wider of %s and %s in either order", (narrow, wide, expected) => {
        expect(combineGrants([{ x: narrow }, { x: wide }])).toEqual({ x: expected });
        expect(combineGrants([{ x: wide }, { x: narrow }])).toEqual({ x: expected });
    });

    it("keeps every permission of every role", () => {
        expect(combineGrants([{ a: "own" }, { b: "all" }])).toEqual({ a: "own", b: "all" });
    });
});
