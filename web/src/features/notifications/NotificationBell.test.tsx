import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetchRoutes, type MockReply } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { NotificationBell } from "./NotificationBell";

const unreadItem = {
    id: "0190a000-0000-7000-8000-000000000012",
    kind: "stage_entered",
    title: "Ann entered Interview loop",
    body: "Software Engineer",
    link: "/jobs/j1/applications/a1",
    read_at: null,
    created_at: "2026-12-15T08:00:00Z",
};
const readItem = {
    ...unreadItem,
    id: "0190a000-0000-7000-8000-000000000011",
    title: "Ben entered Interview loop",
    link: "/jobs/j1/applications/a2",
    read_at: "2026-12-15T07:00:00Z",
};
const twoItems = { status: 200, body: { items: [unreadItem, readItem], unread_count: 1 } };
const noneUnread = { status: 200, body: { items: [readItem], unread_count: 0 } };

// Renders the bell next to other page content, with a landing route for the links.
function renderBell(list: MockReply | MockReply[], routes: Record<string, MockReply> = {}) {
    const spy = mockFetchRoutes({ "GET /api/notifications": list, ...routes });
    const view = renderWithProviders(
        [
            {
                path: "*",
                element: (
                    <>
                        <NotificationBell />
                        <p>Page content</p>
                    </>
                ),
            },
        ],
        "/",
    );
    return { spy, user: userEvent.setup(), ...view };
}

// The calls of one method, as "path" and parsed JSON body.
function callsOf(spy: ReturnType<typeof mockFetchRoutes>, method: string) {
    return spy.mock.calls
        .filter(([, init]) => init?.method === method)
        .map(([path, init]) => ({
            path: String(path),
            body: init?.body ? JSON.parse(String(init.body)) : undefined,
        }));
}

describe("NotificationBell", () => {
    it("shows the unread count on the bell", async () => {
        renderBell(twoItems);
        const bell = await screen.findByRole("button", { name: "Notifications, 1 unread" });
        expect(bell).toHaveTextContent("1");
        expect(bell).toHaveAttribute("aria-expanded", "false");
    });

    it("caps the badge at 99+", async () => {
        renderBell({ status: 200, body: { items: [unreadItem], unread_count: 120 } });
        const bell = await screen.findByRole("button", { name: "Notifications, 120 unread" });
        expect(bell).toHaveTextContent("99+");
    });

    it("opens an item, marks it read and navigates to its link", async () => {
        const { spy, user, router } = renderBell([twoItems, noneUnread], {
            [`POST /api/notifications/${unreadItem.id}/read`]: { status: 204 },
        });
        await user.click(await screen.findByRole("button", { name: "Notifications, 1 unread" }));
        await user.click(screen.getByRole("link", { name: /Ann entered Interview loop/ }));
        expect(router.state.location.pathname).toBe("/jobs/j1/applications/a1");
        expect(screen.queryByRole("region", { name: "Notifications" })).not.toBeInTheDocument();
        // The refetched list has nothing unread, so the bell loses its count.
        expect(await screen.findByRole("button", { name: "Notifications" })).toBeInTheDocument();
        expect(callsOf(spy, "POST")).toEqual([
            { path: `/api/notifications/${unreadItem.id}/read`, body: undefined },
        ]);
    });

    it("does not mark an already read item again", async () => {
        const { spy, user, router } = renderBell(twoItems);
        await user.click(await screen.findByRole("button", { name: "Notifications, 1 unread" }));
        await user.click(screen.getByRole("link", { name: /Ben entered Interview loop/ }));
        expect(router.state.location.pathname).toBe("/jobs/j1/applications/a2");
        expect(callsOf(spy, "POST")).toEqual([]);
    });

    it("mark all read sends the newest id", async () => {
        const { spy, user } = renderBell([twoItems, noneUnread], {
            "POST /api/notifications/read-all": { status: 204 },
        });
        await user.click(await screen.findByRole("button", { name: "Notifications, 1 unread" }));
        await user.click(screen.getByRole("button", { name: "Mark all read" }));
        // Without unread items the button has nothing left to do.
        await waitFor(() =>
            expect(screen.queryByRole("button", { name: "Mark all read" })).not.toBeInTheDocument(),
        );
        expect(callsOf(spy, "POST")).toEqual([
            { path: "/api/notifications/read-all", body: { up_to: unreadItem.id } },
        ]);
    });

    it("closes on Escape and on an outside click", async () => {
        const { user } = renderBell(twoItems);
        const bell = await screen.findByRole("button", { name: "Notifications, 1 unread" });
        await user.click(bell);
        expect(screen.getByRole("region", { name: "Notifications" })).toBeInTheDocument();
        await user.keyboard("{Escape}");
        expect(screen.queryByRole("region", { name: "Notifications" })).not.toBeInTheDocument();
        expect(bell).toHaveFocus();
        await user.click(bell);
        await user.click(screen.getByText("Page content"));
        expect(screen.queryByRole("region", { name: "Notifications" })).not.toBeInTheDocument();
    });

    it("shows the empty state", async () => {
        const { user } = renderBell({ status: 200, body: { items: [], unread_count: 0 } });
        await user.click(await screen.findByRole("button", { name: "Notifications" }));
        const panel = screen.getByRole("region", { name: "Notifications" });
        expect(await within(panel).findByText("No notifications yet")).toBeInTheDocument();
        expect(within(panel).queryByRole("button")).not.toBeInTheDocument();
    });

    it("shows the error in the panel and keeps the shell usable", async () => {
        const { user } = renderBell([{ status: 500 }, twoItems]);
        await user.click(await screen.findByRole("button", { name: "Notifications" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("Could not load notifications.");
        expect(screen.getByText("Page content")).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Retry" }));
        expect(await screen.findByText("Ann entered Interview loop")).toBeInTheDocument();
    });
});
