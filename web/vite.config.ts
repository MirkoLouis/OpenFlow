import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev server proxies /api to the FastAPI backend; the browser Origin header is kept
// (changeOrigin: false) so the backend's CSRF origin check sees the Vite origin.
export default defineConfig({
    plugins: [react(), tailwindcss()],
    server: {
        port: 8080,
        // Fail when the demo holds the port: the API accepts requests from this address only.
        strictPort: true,
        proxy: {
            "/api": {
                target: "http://127.0.0.1:8000",
                changeOrigin: false,
            },
        },
    },
    test: {
        environment: "jsdom",
        globals: true,
        setupFiles: ["./src/test/setup.ts"],
    },
});
