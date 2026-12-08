import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { mockFetchRoutes } from "../../test/mockFetch";
import { renderWithProviders } from "../../test/renderWithProviders";
import { OperationsPage } from "./OperationsPage";

// A /me body carrying the given permissions.
const meBody = (permissions: Record<string, string>) => ({
    user: { id: "u1", email: "a@b.test", display_name: "Ada" },
    org: { id: "o1", name: "Acme", slug: "acme" },
    roles: ["owner"],
    permissions,
});

const baseJob = {
    kind: "send_email",
    attempts: 1,
    max_attempts: 5,
    locked_until: null,
    application_id: "app-1",
    job_id: "posting-1",
    source_transition_id: null,
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    finished_at: null,
};

const deadJob = {
    ...baseJob,
    id: "job-dead",
    status: "dead",
    run_at: "2026-12-02T10:00:00Z",
    last_error: {
        code: "email.smtp_down",
        origin: { module: "openflow.mail", function: "deliver" },
    },
};
const queuedJob = {
    ...baseJob,
    id: "job-queued",
    kind: "notify_role",
    status: "queued",
    run_at: "2026-12-03T10:00:00Z",
    last_error: null,
};

const listBody = {
    items: [deadJob, queuedJob],
    next_before: null,
    counts: { queued: 1, running: 0, succeeded: 4, dead: 1, cancelled: 0 },
};

const detailBody = {
    job: deadJob,
    attempts: [
        {
            id: "att-1",
            attempt: 1,
            started_at: "2026-12-01T10:00:00Z",
            finished_at: "2026-12-01T10:00:05Z",
            outcome: "failed",
            error: { code: "email.smtp_down", message: "smtp unreachable" },
            worker_id: "worker-7",
        },
    ],
};

const routes = [{ path: "/operations", element: <OperationsPage /> }];

// Mocks the session plus the queue endpoints; `extra` overrides or adds routes.
function setup(
    permissions: Record<string, string>,
    extra: Parameters<typeof mockFetchRoutes>[0] = {},
) {
    return mockFetchRoutes({
        "GET /api/auth/me": { status: 200, body: meBody(permissions) },
        "GET /api/jobs-queue": { status: 200, body: listBody },
        "GET /api/jobs-queue/job-dead": { status: 200, body: detailBody },
        ...extra,
    });
}

describe("OperationsPage", () => {
    it("renders status counts and job rows", async () => {
        setup({ "jobs.view": "org" });
        renderWithProviders(routes, "/operations");
        const row = (await screen.findByText("send_email")).closest("tr");
        if (!row) throw new Error("row missing");
        expect(within(row).getByText("app-1")).toBeInTheDocument();
        expect(within(row).getByText("dead")).toBeInTheDocument();
        expect(within(row).getByText("1 / 5")).toBeInTheDocument();
        expect(within(row).getByText(/email\.smtp_down/)).toBeInTheDocument();
        expect(within(row).getByText(/openflow\.mail/)).toBeInTheDocument();
        expect(within(row).getByText(/deliver/)).toBeInTheDocument();
        expect(within(row).getByText(/2026/)).toBeInTheDocument();
        expect(screen.getByText("succeeded: 4")).toBeInTheDocument();
        expect(screen.getByText("queued: 1")).toBeInTheDocument();
    });

    it("expanding a row shows attempt history", async () => {
        setup({ "jobs.view": "org" });
        renderWithProviders(routes, "/operations");
        const buttons = await screen.findAllByRole("button", { name: "Show attempts" });
        await userEvent.setup().click(buttons[0]!);
        expect(await screen.findByText("worker-7")).toBeInTheDocument();
        expect(screen.getByText("smtp unreachable")).toBeInTheDocument();
    });

    it("retry button only on dead rows and only with jobs.retry", async () => {
        setup({ "jobs.view": "org", "jobs.retry": "org" });
        renderWithProviders(routes, "/operations");
        await screen.findByText("send_email");
        // Two rows, one dead: exactly one retry button.
        expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1);
    });

    it("hides retry without jobs.retry", async () => {
        setup({ "jobs.view": "org" });
        renderWithProviders(routes, "/operations");
        await screen.findByText("send_email");
        expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    });

    it("retry posts and refreshes the list", async () => {
        const spy = setup(
            { "jobs.view": "org", "jobs.retry": "org" },
            {
                "POST /api/jobs-queue/job-dead/retry": {
                    status: 200,
                    body: { ...deadJob, status: "queued" },
                },
                "GET /api/jobs-queue": [
                    { status: 200, body: listBody },
                    {
                        status: 200,
                        body: {
                            ...listBody,
                            items: [{ ...deadJob, status: "queued", last_error: null }],
                        },
                    },
                ],
            },
        );
        renderWithProviders(routes, "/operations");
        await userEvent.setup().click(await screen.findByRole("button", { name: "Retry" }));
        // The refreshed list has no dead row left, so the retry button disappears.
        await screen.findAllByText("queued");
        await screen.findByText("send_email");
        const posted = spy.mock.calls.some(
            (call) =>
                String(call[0]) === "/api/jobs-queue/job-dead/retry" &&
                (call[1] as RequestInit | undefined)?.method === "POST",
        );
        expect(posted).toBe(true);
        expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    });

    it("shows the not_dead conflict message", async () => {
        setup(
            { "jobs.view": "org", "jobs.retry": "org" },
            {
                "POST /api/jobs-queue/job-dead/retry": {
                    status: 409,
                    body: {
                        error: {
                            code: "background_job.not_dead",
                            message: "Only dead jobs can be retried.",
                            details: null,
                        },
                    },
                },
            },
        );
        renderWithProviders(routes, "/operations");
        await userEvent.setup().click(await screen.findByRole("button", { name: "Retry" }));
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Only dead jobs can be retried.",
        );
    });

    it("Load more requests before=<next_before> and appends rows", async () => {
        const secondJob = { ...queuedJob, id: "job-second", kind: "remind_after_days" };
        const urls: string[] = [];
        vi.stubGlobal(
            "fetch",
            vi.fn(async (input: RequestInfo | URL) => {
                const url = String(input);
                urls.push(url);
                if (url.startsWith("/api/auth/me")) {
                    return new Response(JSON.stringify(meBody({ "jobs.view": "org" })));
                }
                const isSecondPage = url.includes("before=job-queued");
                const body = isSecondPage
                    ? { ...listBody, items: [secondJob], next_before: null }
                    : { ...listBody, next_before: "job-queued" };
                return new Response(JSON.stringify(body));
            }),
        );
        renderWithProviders(routes, "/operations");
        await userEvent.setup().click(await screen.findByRole("button", { name: "Load more" }));
        expect(await screen.findByText("remind_after_days")).toBeInTheDocument();
        expect(screen.getByText("send_email")).toBeInTheDocument();
        expect(urls.some((url) => url.includes("before=job-queued"))).toBe(true);
        expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
    });

    it("no Load more when next_before is null", async () => {
        setup({ "jobs.view": "org" });
        renderWithProviders(routes, "/operations");
        await screen.findByText("send_email");
        expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
    });

    it("links the application to its board panel when the posting id is known", async () => {
        setup({ "jobs.view": "org" });
        renderWithProviders(routes, "/operations");
        // Both rows belong to the same application.
        const [link] = await screen.findAllByRole("link", { name: "app-1" });
        expect(link).toHaveAttribute("href", "/jobs/posting-1/applications/app-1");
    });

    it("shows plain text when the posting id is missing", async () => {
        setup(
            { "jobs.view": "org" },
            {
                "GET /api/jobs-queue": {
                    status: 200,
                    body: { ...listBody, items: [{ ...deadJob, job_id: null }] },
                },
            },
        );
        renderWithProviders(routes, "/operations");
        expect(await screen.findByText("app-1")).toBeInTheDocument();
        expect(screen.queryByRole("link", { name: "app-1" })).not.toBeInTheDocument();
    });

    it("renders attempts that share an attempt number as separate rows", async () => {
        const errors: unknown[] = [];
        const spy = vi.spyOn(console, "error").mockImplementation((...args) => {
            errors.push(args);
        });
        setup(
            { "jobs.view": "org" },
            {
                "GET /api/jobs-queue/job-dead": {
                    status: 200,
                    body: {
                        job: deadJob,
                        attempts: [
                            {
                                id: "att-a",
                                attempt: 1,
                                started_at: null,
                                finished_at: "2026-12-01T10:00:05Z",
                                outcome: "released",
                                error: null,
                                worker_id: "worker-released",
                            },
                            {
                                id: "att-b",
                                attempt: 1,
                                started_at: null,
                                finished_at: "2026-12-01T10:00:09Z",
                                outcome: "succeeded",
                                error: null,
                                worker_id: "worker-done",
                            },
                        ],
                    },
                },
            },
        );
        renderWithProviders(routes, "/operations");
        const buttons = await screen.findAllByRole("button", { name: "Show attempts" });
        await userEvent.setup().click(buttons[0]!);
        expect(await screen.findByText("worker-released")).toBeInTheDocument();
        expect(screen.getByText("worker-done")).toBeInTheDocument();
        // React warns about duplicate keys through console.error.
        expect(errors).toEqual([]);
        spy.mockRestore();
    });

    it("renders a job whose last_error has only a code", async () => {
        setup(
            { "jobs.view": "org" },
            {
                "GET /api/jobs-queue": {
                    status: 200,
                    body: { ...listBody, items: [{ ...deadJob, last_error: { code: "x.y" } }] },
                },
            },
        );
        renderWithProviders(routes, "/operations");
        const row = (await screen.findByText("send_email")).closest("tr");
        if (!row) throw new Error("row missing");
        expect(within(row).getByText("x.y")).toBeInTheDocument();
    });

    it("clears a previous retry error when a new retry starts", async () => {
        const conflict = {
            status: 409,
            body: {
                error: {
                    code: "background_job.not_dead",
                    message: "Only dead jobs can be retried.",
                    details: null,
                },
            },
        };
        setup(
            { "jobs.view": "org", "jobs.retry": "org" },
            {
                "POST /api/jobs-queue/job-dead/retry": [
                    conflict,
                    { status: 200, body: { ...deadJob, status: "queued" } },
                ],
            },
        );
        renderWithProviders(routes, "/operations");
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Retry" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("Only dead jobs");
        await user.click(screen.getByRole("button", { name: "Retry" }));
        await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    });

    it("keeps the rows and shows a message when a later page fails", async () => {
        vi.stubGlobal(
            "fetch",
            vi.fn(async (input: RequestInfo | URL) => {
                const url = String(input);
                if (url.startsWith("/api/auth/me")) {
                    return new Response(JSON.stringify(meBody({ "jobs.view": "org" })));
                }
                if (url.includes("before=job-queued")) {
                    return new Response(
                        JSON.stringify({
                            error: { code: "internal.unexpected", message: "boom", details: null },
                        }),
                        { status: 500 },
                    );
                }
                return new Response(JSON.stringify({ ...listBody, next_before: "job-queued" }));
            }),
        );
        renderWithProviders(routes, "/operations");
        await userEvent.setup().click(await screen.findByRole("button", { name: "Load more" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("Could not load more jobs");
        // The already loaded rows stay visible and paging can be retried.
        expect(screen.getByText("send_email")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Load more" })).toBeInTheDocument();
    });
});
