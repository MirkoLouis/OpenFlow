import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetch } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { ME_QUERY_KEY } from "./authApi";
import { RequireAuth } from "./RequireAuth";

const meBody = {
    user: { id: "0190a000-0000-7000-8000-000000000001", username: "ada", display_name: "Ada" },
    org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
    roles: ["owner"],
    permissions: {},
};

// A protected route and a login route to land on.
function renderProtected(initialPath: string) {
    return renderWithProviders(
        [
            {
                path: "/secret",
                element: (
                    <RequireAuth>
                        <p>Secret content</p>
                    </RequireAuth>
                ),
            },
            { path: "/login", element: <p>Login page</p> },
        ],
        initialPath,
    );
}

describe("RequireAuth", () => {
    it("redirects to /login?next= on 401", async () => {
        mockFetch({
            status: 401,
            body: { error: { code: "auth.not_authenticated", message: "no", details: null } },
        });
        const { router } = renderProtected("/secret?tab=1");
        expect(await screen.findByText("Login page")).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/login");
        expect(router.state.location.search).toBe("?next=%2Fsecret%3Ftab%3D1");
    });

    it("renders children when authenticated", async () => {
        mockFetch({ status: 200, body: meBody });
        renderProtected("/secret");
        expect(await screen.findByText("Secret content")).toBeInTheDocument();
    });

    // Loads the page, then asks for the session again and gets the second answer.
    async function recheck(status: number, code: string) {
        const fetchSpy = mockFetch(
            { status: 200, body: meBody },
            { status, body: { error: { code, message: "no", details: null } } },
        );
        const rendered = renderProtected("/secret");
        await screen.findByText("Secret content");
        await act(() => rendered.queryClient.invalidateQueries({ queryKey: ME_QUERY_KEY }));
        expect(fetchSpy).toHaveBeenCalledTimes(2);
        return rendered;
    }

    it("keeps the page when a later check fails", async () => {
        const { queryClient } = await recheck(500, "internal.unexpected");
        await waitFor(() => expect(queryClient.getQueryState(ME_QUERY_KEY)?.status).toBe("error"));
        expect(screen.getByText("Secret content")).toBeInTheDocument();
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("leads to the login page when a later check answers 401", async () => {
        const { router } = await recheck(401, "auth.not_authenticated");
        expect(await screen.findByText("Login page")).toBeInTheDocument();
        expect(screen.queryByText("Secret content")).not.toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/login");
    });

    it("shows an error state with retry on non-401 failures", async () => {
        mockFetch(
            { status: 500, body: { error: { code: "internal", message: "boom", details: null } } },
            { status: 200, body: meBody },
        );
        renderProtected("/secret");
        expect(await screen.findByRole("alert")).toHaveTextContent("Could not load your session.");
        await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
        expect(await screen.findByText("Secret content")).toBeInTheDocument();
    });
});
