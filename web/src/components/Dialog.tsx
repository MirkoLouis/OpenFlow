import { useEffect, useId, useRef, type ReactNode } from "react";

interface DialogProps {
    open: boolean;
    onClose: () => void;
    title: string;
    children: ReactNode;
}

// Modal dialog on the native <dialog> element: Escape and the close button call onClose,
// the title labels it, and focus returns to the element that opened it.
export function Dialog({ open, onClose, title, children }: DialogProps) {
    const dialogRef = useRef<HTMLDialogElement>(null);
    const titleId = useId();

    // Opens the modal while `open`; on close or unmount focus goes back to the opener.
    useEffect(() => {
        const dialog = dialogRef.current;
        if (!open || !dialog) return;
        const opener = document.activeElement;
        if (!dialog.open) dialog.showModal();
        return () => {
            if (dialog.open) dialog.close();
            if (opener instanceof HTMLElement) opener.focus();
        };
    }, [open]);

    // Children mount only while open, so heavy content (a PDF) is released on close.
    return (
        <dialog
            ref={dialogRef}
            aria-labelledby={titleId}
            // Escape fires "cancel"; hand the decision to the parent instead of closing natively.
            onCancel={(event) => {
                event.preventDefault();
                onClose();
            }}
            // The element can close natively (e.g. a non-cancelable Escape); keep the parent's
            // state in step. After a parent-driven close `open` is already false, so no double call.
            onClose={() => {
                if (open) onClose();
            }}
            className="m-auto w-full max-w-3xl rounded-lg p-0 backdrop:bg-slate-900/50"
        >
            {open && (
                <div className="flex max-h-[90vh] flex-col">
                    <div className="flex items-center justify-between gap-3 border-b border-slate-200 p-3">
                        <h2 id={titleId} className="text-base font-semibold text-slate-900">
                            {title}
                        </h2>
                        <button
                            type="button"
                            onClick={onClose}
                            className="rounded border border-slate-300 px-3 py-1 text-sm"
                        >
                            Close
                        </button>
                    </div>
                    <div className="overflow-auto p-3">{children}</div>
                </div>
            )}
        </dialog>
    );
}
