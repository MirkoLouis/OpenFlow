import { afterEach, describe, expect, it, vi } from "vitest";
import { loadProgress, newProgress, saveProgress } from "./progress";

const IDS = { jobId: "job-1", mariaId: "maria-1", luisId: "luis-1" };
const KEY = "openflow.tour";

afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
});

// Stores raw text under the tour key, as a corrupt or old write would.
function store(value: unknown) {
    localStorage.setItem(KEY, typeof value === "string" ? value : JSON.stringify(value));
}

describe("progress storage", () => {
    it("starts at step 0 with nothing done and the panel open", () => {
        expect(newProgress(IDS)).toEqual({
            version: 1,
            ids: IDS,
            current: 0,
            done: [],
            collapsed: false,
        });
    });

    it("round-trips saved progress", () => {
        const progress = { ...newProgress(IDS), current: 3, done: ["board", "move"] };
        saveProgress(progress);
        expect(loadProgress()).toEqual(progress);
    });

    it("accepts the closing page as current", () => {
        store({ ...newProgress(IDS), current: 11 });
        expect(loadProgress()?.current).toBe(11);
    });

    it("saving null removes the stored progress", () => {
        saveProgress(newProgress(IDS));
        saveProgress(null);
        expect(loadProgress()).toBeNull();
    });

    it("loads null when nothing is stored", () => {
        expect(loadProgress()).toBeNull();
    });

    it.each([
        ["text that is not JSON", "{oops"],
        ["a wrong version", { ...newProgress(IDS), version: 2 }],
        ["current below 0", { ...newProgress(IDS), current: -1 }],
        ["current above 11", { ...newProgress(IDS), current: 12 }],
        ["a fractional current", { ...newProgress(IDS), current: 1.5 }],
        ["a non-numeric current", { ...newProgress(IDS), current: "1" }],
        ["a missing id", { ...newProgress(IDS), ids: { jobId: "j", mariaId: "m" } }],
        ["an empty id", { ...newProgress(IDS), ids: { ...IDS, luisId: "" } }],
        ["an unknown step id in done", { ...newProgress(IDS), done: ["board", "nope"] }],
        ["a repeated step id in done", { ...newProgress(IDS), done: ["board", "board"] }],
        ["a non-boolean collapsed", { ...newProgress(IDS), collapsed: "yes" }],
        ["null", null],
        ["an array", []],
    ])("loads null for %s", (_name, value) => {
        store(value);
        expect(loadProgress()).toBeNull();
    });

    it("loads null when reading storage throws", () => {
        vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
            throw new Error("blocked");
        });
        expect(loadProgress()).toBeNull();
    });

    it("saves silently when writing storage throws", () => {
        vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
            throw new Error("full");
        });
        expect(() => saveProgress(newProgress(IDS))).not.toThrow();
    });

    it("removes silently when storage throws", () => {
        vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
            throw new Error("blocked");
        });
        expect(() => saveProgress(null)).not.toThrow();
    });
});
