import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { Dialog } from "./Dialog";

// A button that opens a dialog, so focus restoration can be observed.
function Harness({ onClose }: { onClose?: () => void }) {
    const [open, setOpen] = useState(false);
    return (
        <>
            <button type="button" onClick={() => setOpen(true)}>
                Open
            </button>
            <Dialog
                open={open}
                onClose={() => {
                    onClose?.();
                    setOpen(false);
                }}
                title="Preview"
            >
                <p>Body text</p>
            </Dialog>
        </>
    );
}

describe("Dialog", () => {
    it("dialog closes on Escape and restores focus", async () => {
        const user = userEvent.setup();
        render(<Harness />);
        const opener = screen.getByRole("button", { name: "Open" });
        await user.click(opener);
        const dialog = screen.getByRole("dialog", { name: "Preview" });
        expect(dialog).toBeInTheDocument();
        expect(screen.getByText("Body text")).toBeInTheDocument();
        // Browsers fire a cancel event on the <dialog> when Escape is pressed.
        fireEvent(dialog, new Event("cancel", { cancelable: true }));
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        expect(opener).toHaveFocus();
    });

    it("follows a native close event once and can reopen", async () => {
        const user = userEvent.setup();
        const onClose = vi.fn();
        render(<Harness onClose={onClose} />);
        const opener = screen.getByRole("button", { name: "Open" });
        await user.click(opener);
        // The element closed itself natively (cancel was not cancelable).
        const dialog = screen.getByRole("dialog", { name: "Preview" });
        dialog.removeAttribute("open");
        fireEvent(dialog, new Event("close"));
        expect(onClose).toHaveBeenCalledTimes(1);
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        await user.click(opener);
        expect(screen.getByRole("dialog", { name: "Preview" })).toBeInTheDocument();
    });

    it("closes with the close button", async () => {
        const user = userEvent.setup();
        render(<Harness />);
        await user.click(screen.getByRole("button", { name: "Open" }));
        await user.click(screen.getByRole("button", { name: "Close" }));
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
});
