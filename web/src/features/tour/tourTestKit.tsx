import { vi } from "vitest";
import { sampleUsername, type SampleLogin } from "../auth/sampleAccounts";
import { loadProgress, newProgress, saveProgress } from "./progress";
import type { SampleIds } from "./steps";

export const IDS: SampleIds = { jobId: "job-1", mariaId: "maria-1", luisId: "luis-1" };
export const DEMO_REPLY = { password: "demo-pw", inbox_url: "http://localhost:8025" };

export type Org = "demo-a" | "demo-b";
type Reply = { status: number; body?: unknown };

// A scripted copy of the server: who is signed in, what the sample data looks like.
export interface World {
    user: { login: SampleLogin; org: Org } | null;
    demo: boolean;
    mariaStage: string;
    luisStage: string;
    documents: unknown[];
    notifications: unknown[];
    jobsByOrg: Record<Org, { id: string; title: string }[]>;
    loginReply: Reply | Promise<Reply> | null; // overrides the next logins
    loginNetworkFailure: boolean; // logins never reach the server
    logoutReply: Reply | null; // overrides the logout answer
    logoutNetworkFailure: boolean; // logouts never reach the server
    boardOverride: Reply | null;
    moveReply: Reply | null; // answer to POST .../moves
    calls: string[]; // "METHOD /path" of every request
}

// A fresh world: the demo is on, nobody signed in, Maria in Applied, Luis in Ranking.
export function newWorld(overrides: Partial<World> = {}): World {
    return {
        user: null,
        demo: true,
        mariaStage: "applied",
        luisStage: "ranking",
        documents: [],
        notifications: [],
        jobsByOrg: {
            "demo-a": [{ id: IDS.jobId, title: "DepEd Teacher I" }],
            "demo-b": [{ id: "other-job", title: "DepEd Teacher I" }],
        },
        loginReply: null,
        loginNetworkFailure: false,
        logoutReply: null,
        logoutNetworkFailure: false,
        boardOverride: null,
        moveReply: null,
        calls: [],
        ...overrides,
    };
}

const ORG_NAMES: Record<Org, string> = { "demo-a": "Demo A", "demo-b": "Demo B" };

// The /me payload of a sample user.
export function meBodyFor(login: SampleLogin, org: Org) {
    return {
        user: {
            id: `user-${login}-${org}`,
            username: sampleUsername(login, org),
            display_name: login,
        },
        org: { id: `org-${org}`, name: ORG_NAMES[org], slug: org },
        roles: [login],
        permissions: { "jobs.view": "all" },
    };
}

// Splits "<login>@<org>.test" back into the sample user it names, or null.
function parseSample(username: string): { login: SampleLogin; org: Org } | null {
    const match = /^(.+)@(demo-[ab])\.test$/.exec(username);
    if (!match) return null;
    return { login: match[1] as SampleLogin, org: match[2] as Org };
}

function applicationBody(id: string, stage: string) {
    return {
        id,
        version: 1,
        current_stage_key: stage,
        current_stage_name: stage,
        job: { id: IDS.jobId, title: "DepEd Teacher I" },
        candidate: { id: "c", full_name: "x", email: null, phone: null },
        history: [],
        allowed_moves: [],
        current_form: null,
    };
}

const ok = (body: unknown): Reply => ({ status: 200, body });

// Answers one request from the world; undefined means "no such route".
async function answer(world: World, method: string, path: string, body: unknown): Promise<Reply> {
    if (method === "GET" && path === "/api/demo") {
        return world.demo ? ok(DEMO_REPLY) : { status: 404 };
    }
    if (method === "GET" && path === "/api/auth/me") {
        if (!world.user) return { status: 401 };
        return ok(meBodyFor(world.user.login, world.user.org));
    }
    if (method === "POST" && path === "/api/auth/logout") {
        if (world.logoutNetworkFailure) throw new TypeError("Failed to fetch");
        if (world.logoutReply) return world.logoutReply;
        world.user = null;
        return { status: 204 };
    }
    if (method === "POST" && path === "/api/auth/login") {
        if (world.loginNetworkFailure) throw new TypeError("Failed to fetch");
        const reply = world.loginReply ? await world.loginReply : null;
        if (reply) return reply;
        const sample = parseSample(String((body as { username: string }).username));
        if (!sample) return { status: 401, body: errorBody("auth.invalid_credentials") };
        world.user = sample;
        return ok({ status: "signed_in", me: meBodyFor(sample.login, sample.org) });
    }
    if (!world.user) return { status: 401 };
    return answerData(world, method, path);
}

const errorBody = (code: string) => ({ error: { code, message: code, details: null } });

// Data routes, answered for the signed-in user.
function answerData(world: World, method: string, path: string): Reply {
    if (method === "POST" && path === `/api/applications/${IDS.mariaId}/moves`) {
        return world.moveReply ?? { status: 404 };
    }
    if (method !== "GET") return { status: 404 };
    if (path === "/api/jobs") return ok(world.jobsByOrg[world.user?.org ?? "demo-a"]);
    if (path === `/api/jobs/${IDS.jobId}/board`) {
        if (world.boardOverride) return world.boardOverride;
        const card = (id: string, name: string) => ({
            id,
            candidate_name: name,
            days_in_stage: 1,
            version: 1,
        });
        return ok({
            job: { id: IDS.jobId, title: "DepEd Teacher I" },
            columns: [
                {
                    stage_key: "applied",
                    name: "Applied",
                    milestone: "x",
                    applications: [
                        card(IDS.mariaId, "Maria Santos"),
                        card(IDS.luisId, "Luis Garcia"),
                    ],
                },
            ],
        });
    }
    if (path === `/api/applications/${IDS.mariaId}`) {
        return ok(applicationBody(IDS.mariaId, world.mariaStage));
    }
    if (path === `/api/applications/${IDS.luisId}`) {
        return ok(applicationBody(IDS.luisId, world.luisStage));
    }
    if (path === `/api/applications/${IDS.mariaId}/submissions`) return ok([]);
    if (path === `/api/applications/${IDS.luisId}/documents`) return ok(world.documents);
    if (path === "/api/notifications") {
        return ok({ items: world.notifications, unread_count: 0 });
    }
    return { status: 404 };
}

// Stubs fetch with the scripted world; returns the world so a test can change it mid-way.
export function serveWorld(world: World): World {
    vi.stubGlobal(
        "fetch",
        vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
            const method = init?.method ?? "GET";
            const path = String(input).split("?")[0] ?? "";
            world.calls.push(`${method} ${path}`);
            const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
            const reply = await answer(world, method, path, body);
            const text = reply.body === undefined ? null : JSON.stringify(reply.body);
            return new Response(reply.status === 204 ? null : text, { status: reply.status });
        }),
    );
    return world;
}

// Saves a started tour at the given step, for the sample ids.
export function startedAt(current: number, extra: Partial<ReturnType<typeof newProgress>> = {}) {
    saveProgress({ ...newProgress(IDS), current, ...extra });
}

// The tour progress as saved right now.
export const savedProgress = () => loadProgress();

// A promise the test settles by hand, so no real wait is needed.
export function deferred<T>() {
    let resolve!: (value: T) => void;
    const promise = new Promise<T>((done) => {
        resolve = done;
    });
    return { promise, resolve };
}
