import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// Unmount rendered trees and restore stubbed globals after every test.
afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});
