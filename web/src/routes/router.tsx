import { createBrowserRouter, type RouteObject } from "react-router";
import { LoginPage } from "../features/auth/LoginPage";
import { RequireAuth } from "../features/auth/RequireAuth";
import { AppShell, EmptyState } from "./AppShell";

// Route tree; later phases add children under the authenticated shell.
export const appRoutes: RouteObject[] = [
    { path: "/login", element: <LoginPage /> },
    {
        path: "/",
        element: (
            <RequireAuth>
                <AppShell />
            </RequireAuth>
        ),
        children: [{ index: true, element: <EmptyState /> }],
    },
];

export const createAppRouter = () => createBrowserRouter(appRoutes);
