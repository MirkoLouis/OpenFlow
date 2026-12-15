import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "react-router";
import { queryClient } from "./lib/queryClient";
import { createAppRouter } from "./routes/router";
import "@fontsource/inconsolata/latin-400.css";
import "./styles.css";

const rootElement = document.getElementById("root");
if (!rootElement) throw new Error("Missing #root element");

// Mount the app with the shared QueryClient and the browser router.
createRoot(rootElement).render(
    <StrictMode>
        <QueryClientProvider client={queryClient}>
            <RouterProvider router={createAppRouter()} />
        </QueryClientProvider>
    </StrictMode>,
);
