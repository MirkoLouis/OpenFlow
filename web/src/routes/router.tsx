import { createBrowserRouter, type RouteObject } from "react-router";
import { AccountSecurityPage } from "../features/account/AccountSecurityPage";
import { ApplicationPanel } from "../features/application/ApplicationPanel";
import { BoardPage } from "../features/board/BoardPage";
import { JobsPage } from "../features/jobs/JobsPage";
import { OperationsPage } from "../features/operations/OperationsPage";
import { CreateUserPage } from "../features/users/CreateUserPage";
import { EditUserPage } from "../features/users/EditUserPage";
import { UsersPage } from "../features/users/UsersPage";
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
        children: [
            { index: true, element: <EmptyState /> },
            { path: "account", element: <AccountSecurityPage /> },
            { path: "jobs", element: <JobsPage /> },
            { path: "operations", element: <OperationsPage /> },
            { path: "users", element: <UsersPage /> },
            { path: "users/new", element: <CreateUserPage /> },
            { path: "users/:userId", element: <EditUserPage /> },
            {
                path: "jobs/:jobId",
                element: <BoardPage />,
                children: [{ path: "applications/:applicationId", element: <ApplicationPanel /> }],
            },
        ],
    },
];

export const createAppRouter = () => createBrowserRouter(appRoutes);
