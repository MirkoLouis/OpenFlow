import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider, type RouteObject } from "react-router";
import { createQueryClient } from "../lib/queryClient";

// Renders a route tree in a memory router with a fresh QueryClient; returns the router.
export function renderWithProviders(routes: RouteObject[], initialPath: string) {
    const router = createMemoryRouter(routes, { initialEntries: [initialPath] });
    const queryClient = createQueryClient();
    render(
        <QueryClientProvider client={queryClient}>
            <RouterProvider router={router} />
        </QueryClientProvider>,
    );
    return { router, queryClient };
}
