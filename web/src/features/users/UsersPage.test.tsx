import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { appRoutes } from "../../routes/router";
import { renderWithProviders } from "../../test/renderWithProviders";
import { count, errorReply, stubApi, type Reply } from "../../test/stubApi";
import { forgetSession } from "../auth/useSwitchUser";
import { UsersPage } from "./UsersPage";
import { FORM_OPTIONS_KEY, USERS_KEY } from "./usersApi";

const USERS = "GET /api/users";
const OPTIONS = "GET /api/users/form-options";

// A /me body holding the given permission keys.
const meBody = (permissions: string[]) => ({
    user: { id: "u-ada", username: "ada", display_name: "Ada Cruz" },
    org: { id: "o1", name: "Acme", slug: "acme" },
    roles: ["owner"],
    permissions: Object.fromEntries(permissions.map((key) => [key, "all"])),
});

// One catalog permission.
const permission = (key: string, label: string) => ({
    key,
    label,
    description: label,
    depends_on: [],
});

const formOptions = {
    roles: [
        { key: "owner", name: "Owner", grants: {}, assignable: true, requires_mfa: false },
        { key: "recruiter", name: "Recruiter", grants: {}, assignable: true, requires_mfa: false },
        { key: "evaluator", name: "Evaluator", grants: {}, assignable: true, requires_mfa: false },
    ],
    areas: [
        {
            area: "Candidates",
            permissions: [
                permission("candidate.view", "View candidates"),
                permission("candidate.export", "Export candidates"),
            ],
        },
        {
            area: "Evaluations",
            permissions: [permission("evaluation.view_own", "View own evaluations")],
        },
        { area: "Reports", permissions: [permission("report.export", "Export reports")] },
        { area: "Administration", permissions: [permission("user.view", "View users")] },
    ],
    mfa_enforced: true,
};

// A listed user; the overrides say what differs.
const user = (overrides: Record<string, unknown>) => ({
    email: null,
    role_keys: ["recruiter"],
    grants: {},
    is_active: true,
    password_expires_at: null,
    mfa: "off",
    mfa_policy: "roles",
    is_self: false,
    can_manage: false,
    ...overrides,
});

const ada = user({
    id: "u-ada",
    username: "ada",
    display_name: "Ada Cruz",
    email: "ada@demo.test",
    role_keys: ["owner"],
    grants: {
        "candidate.view": "all",
        "candidate.export": "all",
        "evaluation.view_own": "all",
        "report.export": "all",
        "user.view": "all",
    },
    mfa: "on",
    mfa_policy: "roles",
    is_self: true,
});
const ben = user({
    id: "u-ben",
    username: "ben.reyes",
    display_name: "Ben Reyes",
    role_keys: ["recruiter", "retired_role"],
    // The last key is not in the catalog and must not be counted.
    grants: {
        "candidate.view": "assigned",
        "candidate.export": "all",
        "evaluation.view_own": "own",
        "gone.permission": "all",
    },
    mfa: "required",
    mfa_policy: "roles",
    can_manage: true,
});
const cora = user({
    id: "u-cora",
    username: "cora",
    display_name: "Cora Lim",
    role_keys: ["evaluator"],
    grants: { "report.export": "all" },
    // 23 December in Manila, still the 22nd in UTC.
    password_expires_at: "2026-12-22T20:00:00Z",
});
const dan = user({
    id: "u-dan",
    username: "dan",
    display_name: "Dan Uy",
    grants: { "candidate.view": "all" },
    is_active: false,
    password_expires_at: "2026-12-01T00:00:00Z",
    can_manage: true,
});

const ALL_PERMISSIONS = ["user.view", "user.invite", "role.manage"];

// Stubs the session and both user endpoints.
function setup(
    permissions: string[] = ALL_PERMISSIONS,
    routes: Record<string, (Reply | Promise<Reply>)[]> = {},
) {
    return stubApi({
        "GET /api/auth/me": [{ status: 200, body: meBody(permissions) }],
        "GET /api/notifications": [{ status: 200, body: { items: [], unread_count: 0 } }],
        [USERS]: [{ status: 200, body: [ada, ben, cora, dan] }],
        [OPTIONS]: [{ status: 200, body: formOptions }],
        ...routes,
    });
}

// The page alone at /users.
const renderPage = () =>
    renderWithProviders([{ path: "/users", element: <UsersPage /> }], "/users");

// The table row of a user, found by its row header.
async function findRow(name: string): Promise<HTMLElement> {
    const header = await screen.findByRole("rowheader", { name: new RegExp(name) });
    return header.closest("tr") as HTMLElement;
}

// The names in the listed rows, in order.
const listedNames = () =>
    screen.queryAllByRole("rowheader").map((header) => header.firstElementChild?.textContent);

beforeEach(() => {
    vi.stubEnv("TZ", "Asia/Manila");
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-10T12:00:00Z"));
});

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllEnvs();
});

describe("UsersPage access", () => {
    it("is served at /users inside the shell", async () => {
        setup();
        renderWithProviders(appRoutes, "/users");
        expect(await screen.findByRole("heading", { name: "Users" })).toBeInTheDocument();
        expect(await findRow("Ben Reyes")).toBeInTheDocument();
    });

    it("shows no list and requests no users without user.view", async () => {
        const log = setup(["user.invite", "role.manage"]);
        renderPage();
        expect(
            await screen.findByText("You do not have permission to view users."),
        ).toBeInTheDocument();
        expect(screen.queryByRole("table")).not.toBeInTheDocument();
        expect(screen.queryByRole("link", { name: "Create user" })).not.toBeInTheDocument();
        expect(count(log, USERS)).toBe(0);
        expect(count(log, OPTIONS)).toBe(0);
    });

    it("shows Create user with user.invite", async () => {
        setup(["user.view", "user.invite"]);
        renderPage();
        expect(await screen.findByRole("link", { name: "Create user" })).toHaveAttribute(
            "href",
            "/users/new",
        );
    });

    it("hides Create user without user.invite", async () => {
        setup(["user.view"]);
        renderPage();
        await findRow("Ben Reyes");
        expect(screen.queryByRole("link", { name: "Create user" })).not.toBeInTheDocument();
    });

    it("links Edit for manageable users and for oneself with role.manage", async () => {
        setup();
        renderPage();
        const benRow = await findRow("Ben Reyes");
        expect(within(benRow).getByRole("link", { name: "Edit Ben Reyes" })).toHaveAttribute(
            "href",
            "/users/u-ben",
        );
        const adaRow = await findRow("Ada Cruz");
        expect(within(adaRow).getByRole("link", { name: "Edit Ada Cruz" })).toHaveAttribute(
            "href",
            "/users/u-ada",
        );
        expect(within(await findRow("Cora Lim")).queryByRole("link")).not.toBeInTheDocument();
    });

    it("offers no Edit for oneself without role.manage", async () => {
        setup(["user.view"]);
        renderPage();
        expect(within(await findRow("Ada Cruz")).queryByRole("link")).not.toBeInTheDocument();
        expect(within(await findRow("Ben Reyes")).getByRole("link")).toBeInTheDocument();
    });

    it("drops the list from the cache when the session ends", async () => {
        setup();
        const { queryClient } = renderPage();
        await findRow("Ben Reyes");
        expect(queryClient.getQueryData(USERS_KEY)).toBeDefined();
        forgetSession(queryClient);
        expect(queryClient.getQueryData(USERS_KEY)).toBeUndefined();
        expect(queryClient.getQueryData(FORM_OPTIONS_KEY)).toBeUndefined();
    });
});

describe("UsersPage columns", () => {
    it("has a header for every column", async () => {
        setup();
        renderPage();
        await findRow("Ben Reyes");
        expect(screen.getAllByRole("columnheader").map((header) => header.textContent)).toEqual([
            "User",
            "Roles",
            "Privileges",
            "MFA",
            "Actions",
        ]);
    });

    it("shows name, username and email address", async () => {
        setup();
        renderPage();
        const header = within(await findRow("Ada Cruz")).getByRole("rowheader");
        expect(within(header).getByText("Ada Cruz")).toBeInTheDocument();
        expect(within(header).getByText("ada")).toBeInTheDocument();
        expect(within(header).getByText("ada@demo.test")).toBeInTheDocument();
    });

    it("names each row header by the display name only", async () => {
        setup();
        renderPage();
        await findRow("Ben Reyes");
        expect(screen.getByRole("rowheader", { name: "Ada Cruz" })).toHaveTextContent(
            "ada@demo.test",
        );
        expect(screen.getByRole("rowheader", { name: "Cora Lim" })).toHaveTextContent(
            "New, password valid until 23 Dec",
        );
    });

    it("names roles from the form options and shows an unknown key as it is", async () => {
        setup();
        renderPage();
        expect(
            within(await findRow("Ben Reyes")).getByText("Recruiter, retired_role"),
        ).toBeInTheDocument();
        expect(within(await findRow("Cora Lim")).getByText("Evaluator")).toBeInTheDocument();
    });

    it.each([
        ["Ada Cruz", "On"],
        ["Ben Reyes", "Required, not set up"],
        ["Cora Lim", "Off"],
    ])("shows the MFA state of %s as %s", async (name, label) => {
        setup();
        renderPage();
        expect(within(await findRow(name)).getByRole("cell", { name: label })).toBeInTheDocument();
    });

    it("counts the granted permissions of the catalog", async () => {
        setup();
        renderPage();
        expect(
            within(await findRow("Ada Cruz")).getByRole("button", {
                name: "All 5 · show privileges of Ada Cruz",
            }),
        ).toBeInTheDocument();
        expect(
            within(await findRow("Ben Reyes")).getByRole("button", {
                name: "3 of 5 · show privileges of Ben Reyes",
            }),
        ).toBeInTheDocument();
    });

    it("says who can export candidates or reports", async () => {
        setup();
        renderPage();
        await userEvent.setup().click(await screen.findByRole("checkbox", { name: "Active only" }));
        expect(within(await findRow("Ben Reyes")).getByText("Can export data")).toBeInTheDocument();
        expect(within(await findRow("Cora Lim")).getByText("Can export data")).toBeInTheDocument();
        expect(
            within(await findRow("Dan Uy")).queryByText("Can export data"),
        ).not.toBeInTheDocument();
    });

    it("opens one user's privileges by area with label and scope", async () => {
        setup();
        renderPage();
        const row = await findRow("Ben Reyes");
        const toggle = within(row).getByRole("button", { name: /privileges of Ben Reyes/ });
        expect(toggle).toHaveAttribute("aria-expanded", "false");
        expect(screen.queryByText("View candidates: Assigned jobs")).not.toBeInTheDocument();

        await userEvent.setup().click(toggle);

        expect(toggle).toHaveAttribute("aria-expanded", "true");
        expect(toggle).toHaveAccessibleName("3 of 5 · hide privileges of Ben Reyes");
        expect(within(row).getByText("Candidates")).toBeInTheDocument();
        expect(within(row).getByText("View candidates: Assigned jobs")).toBeInTheDocument();
        expect(within(row).getByText("Export candidates: All")).toBeInTheDocument();
        expect(within(row).getByText("Evaluations")).toBeInTheDocument();
        expect(within(row).getByText("View own evaluations: Own")).toBeInTheDocument();
        // Areas without a granted permission are left out.
        expect(within(row).queryByText("Reports")).not.toBeInTheDocument();
        expect(within(row).queryByText("Administration")).not.toBeInTheDocument();
        // The other rows stay closed.
        expect(screen.getByRole("button", { name: /privileges of Ada Cruz/ })).toHaveAttribute(
            "aria-expanded",
            "false",
        );
    });

    it("shows until when a temporary password is valid, in the local time zone", async () => {
        setup();
        renderPage();
        expect(
            within(await findRow("Cora Lim")).getByText("New, password valid until 23 Dec"),
        ).toBeInTheDocument();
        expect(within(await findRow("Ben Reyes")).queryByText(/password/i)).not.toBeInTheDocument();
    });

    it("adds the year when it is not the current one", async () => {
        const later = { ...cora, password_expires_at: "2027-01-02T03:00:00Z" };
        setup(ALL_PERMISSIONS, { [USERS]: [{ status: 200, body: [later] }] });
        renderPage();
        expect(await screen.findByText("New, password valid until 2 Jan 2027")).toBeInTheDocument();
    });

    it("judges the current year in the user's time zone", async () => {
        // 1 January 2027 in Manila, still 2026 in UTC.
        const newYear = { ...cora, password_expires_at: "2026-12-31T20:00:00Z" };
        setup(ALL_PERMISSIONS, { [USERS]: [{ status: 200, body: [newYear] }] });
        renderPage();
        expect(await screen.findByText("New, password valid until 1 Jan 2027")).toBeInTheDocument();
    });

    it("says that an expired temporary password expired, and marks an inactive user", async () => {
        setup();
        renderPage();
        await userEvent.setup().click(await screen.findByRole("checkbox", { name: "Active only" }));
        const row = await findRow("Dan Uy");
        expect(within(row).getByText("Temporary password expired")).toBeInTheDocument();
        expect(within(row).getByText("Inactive")).toBeInTheDocument();
        expect(within(await findRow("Ben Reyes")).queryByText("Inactive")).not.toBeInTheDocument();
    });
});

describe("UsersPage search", () => {
    // Renders the loaded list and returns the user events, the search box and the checkbox.
    async function loaded() {
        setup();
        renderPage();
        await findRow("Ben Reyes");
        return {
            events: userEvent.setup(),
            search: screen.getByRole("searchbox", { name: "Search" }),
            activeOnly: screen.getByRole("checkbox", { name: "Active only" }),
        };
    }

    it("lists only active users until Active only is unticked", async () => {
        const { events, activeOnly } = await loaded();
        expect(activeOnly).toBeChecked();
        expect(listedNames()).toEqual(["Ada Cruz", "Ben Reyes", "Cora Lim"]);
        await events.click(activeOnly);
        expect(listedNames()).toEqual(["Ada Cruz", "Ben Reyes", "Cora Lim", "Dan Uy"]);
    });

    it("matches anywhere in the name, ignoring case and surrounding spaces", async () => {
        const { events, search } = await loaded();
        await events.type(search, "  N REY ");
        expect(listedNames()).toEqual(["Ben Reyes"]);
    });

    it("matches the username", async () => {
        const { events, search } = await loaded();
        await events.type(search, "N.RE");
        expect(listedNames()).toEqual(["Ben Reyes"]);
    });

    it("works together with Active only", async () => {
        const { events, search, activeOnly } = await loaded();
        await events.type(search, "uy");
        expect(listedNames()).toEqual([]);
        await events.click(activeOnly);
        expect(listedNames()).toEqual(["Dan Uy"]);
    });

    it("does not search email addresses and says when nothing matches", async () => {
        const { events, search } = await loaded();
        // A screen reader announces words put into an element it already watches.
        const status = screen.getByRole("status");
        expect(status).toBeEmptyDOMElement();
        await events.type(search, "demo.test");
        expect(status).toBeInTheDocument();
        expect(status).toHaveTextContent("No users match.");
        expect(screen.queryByRole("table")).not.toBeInTheDocument();
    });
});

describe("UsersPage loading and failure", () => {
    it("says it is loading", async () => {
        setup(ALL_PERMISSIONS, { [USERS]: [new Promise<Reply>(() => {})] });
        const { queryClient } = renderPage();
        await waitFor(() =>
            expect(queryClient.getQueryState(USERS_KEY)?.fetchStatus).toBe("fetching"),
        );
        expect(screen.getByRole("status")).toHaveTextContent("Loading...");
    });

    it.each([
        ["users", USERS, "Could not load users."],
        ["form options", OPTIONS, "Could not load roles and permissions."],
    ])("offers Retry when the %s cannot be loaded", async (_name, route, message) => {
        const body = route === USERS ? [ben] : formOptions;
        setup(ALL_PERMISSIONS, {
            [route]: [errorReply(500, "server.error"), { status: 200, body }],
        });
        renderPage();
        expect(await screen.findByRole("alert")).toHaveTextContent(message);
        await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
        expect(await findRow("Ben Reyes")).toBeInTheDocument();
    });

    it("rejects an answer that does not match the expected shape", async () => {
        setup(ALL_PERMISSIONS, { [USERS]: [{ status: 200, body: [{ id: "u-x" }] }] });
        renderPage();
        expect(await screen.findByRole("alert")).toHaveTextContent("Could not load users.");
    });

    it("rejects form options that do not match the expected shape", async () => {
        setup(ALL_PERMISSIONS, { [OPTIONS]: [{ status: 200, body: { roles: [] } }] });
        renderPage();
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Could not load roles and permissions.",
        );
    });
});
