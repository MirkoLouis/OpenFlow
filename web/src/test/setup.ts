import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// jsdom ships <dialog> without showModal/close; emulate the open state so modals can be tested.
HTMLDialogElement.prototype.showModal = function showModal() {
    this.setAttribute("open", "");
};
HTMLDialogElement.prototype.close = function close() {
    this.removeAttribute("open");
};

// Unmount rendered trees and restore stubbed globals after every test.
afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});
