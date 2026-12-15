import { afterEach, describe, expect, it, vi } from "vitest";
import { downloadTextFile } from "./downloadTextFile";

describe("downloadTextFile", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        vi.useRealTimers();
    });

    it("offers the text as a named file and revokes the Blob URL", async () => {
        vi.useFakeTimers();
        let blob: Blob | undefined;
        const create = vi.fn((made: Blob) => {
            blob = made;
            return "blob:test-url";
        });
        const revoke = vi.fn();
        vi.stubGlobal("URL", { createObjectURL: create, revokeObjectURL: revoke });
        const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

        downloadTextFile("notes.txt", "line one\nline two\n");

        expect(click).toHaveBeenCalledTimes(1);
        expect(blob?.type).toBe("text/plain;charset=utf-8");
        expect(await blob?.text()).toBe("line one\nline two\n");
        await vi.runAllTimersAsync();
        expect(revoke).toHaveBeenCalledWith("blob:test-url");
        expect(document.querySelector("a[download]")).toBeNull();
        click.mockRestore();
    });
});
