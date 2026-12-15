import { describe, expect, it } from "vitest";
import type { ApplicationDetail, Submission } from "../application/queries";
import type { DocumentItem } from "../documents/queries";
import type { NotificationItem } from "../notifications/queries";
import type { ObservedResponse } from "../../lib/apiClient";
import {
    DEPED_JOB_TITLE,
    LUIS_NAME,
    MARIA_NAME,
    TOUR_STEPS,
    type SampleIds,
    type TourFacts,
    type TourStep,
} from "./steps";

const IDS: SampleIds = { jobId: "job-1", mariaId: "maria-1", luisId: "luis-1" };

// Only the stage matters to the checks; the rest of the detail is filler.
function application(id: string, stage: string): ApplicationDetail {
    return {
        id,
        version: 1,
        current_stage_key: stage,
        current_stage_name: stage,
        allowed_moves: [],
        current_form: null,
        history: [],
    } as unknown as ApplicationDetail;
}

const maria = (stage: string) => application(IDS.mariaId, stage);
const luis = (stage: string) => application(IDS.luisId, stage);

function submission(stageKey: string): Submission {
    return { stage_key: stageKey } as Submission;
}

function notification(title: string, readAt: string | null): NotificationItem {
    return { title, read_at: readAt } as NotificationItem;
}

function facts(overrides: Partial<TourFacts> = {}): TourFacts {
    return { pathname: "/jobs", ...overrides };
}

function response(overrides: Partial<ObservedResponse>): ObservedResponse {
    return { method: "GET", path: "/", status: 200, code: null, ...overrides };
}

function step(id: string): TourStep {
    const found = TOUR_STEPS.find((candidate) => candidate.id === id);
    if (!found) throw new Error(`no step ${id}`);
    return found;
}

const GATE_REFUSED = response({
    method: "POST",
    path: `/api/applications/${IDS.mariaId}/moves`,
    status: 422,
    code: "move.gate_failed",
});
const PREVIEW_OPENED = response({ path: "/api/documents/doc-1/download" });
const ATTEMPTS_OPENED = response({ path: "/api/jobs-queue/queue-1" });
const MARIA_HIDDEN = response({
    path: `/api/applications/${IDS.mariaId}`,
    status: 404,
    code: "not_found",
});

describe("TOUR_STEPS", () => {
    it("has the eleven steps in order with unique ids", () => {
        expect(TOUR_STEPS.map((candidate) => candidate.id)).toEqual([
            "board",
            "move",
            "email",
            "gate",
            "form",
            "history",
            "document",
            "notification",
            "operations",
            "roles",
            "organizations",
        ]);
    });

    it("names the sample people and the job in the copy", () => {
        expect(MARIA_NAME).toBe("Maria Santos");
        expect(LUIS_NAME).toBe("Luis Garcia");
        expect(DEPED_JOB_TITLE).toBe("DepEd Teacher I");
    });

    it("gives every step all its text and a path", () => {
        for (const candidate of TOUR_STEPS) {
            expect(candidate.title, candidate.id).not.toBe("");
            expect(candidate.instruction, candidate.id).not.toBe("");
            expect(candidate.why, candidate.id).not.toBe("");
            expect(candidate.doneText, candidate.id).not.toBe("");
            expect(candidate.path(IDS), candidate.id).toMatch(/^\//);
        }
    });

    it("tells a visitor without a form to go back to step 2", () => {
        expect(step("form").instruction).toContain("If there is no form");
        expect(step("form").instruction).toContain("go back to step 2");
    });

    it("uses they and them for the sample people in every text", () => {
        for (const candidate of TOUR_STEPS) {
            const text = [candidate.instruction, candidate.why, candidate.doneText].join(" ");
            expect(text, candidate.id).not.toMatch(/\b(she|her|hers|he|his|him)\b/i);
        }
    });

    it("says the form is open to team members and to HR admins for every job", () => {
        expect(step("form").why).toContain("whose team they are on");
        expect(step("form").why).toContain("HR admins can score for every job");
    });

    it("shares one account object between steps of the same user", () => {
        expect(step("move").account).toBe(step("board").account);
        expect(step("history").account).toBe(step("gate").account);
        expect(step("notification").account).toBe(step("form").account);
    });

    it.each([
        ["board", "recruiter", "demo-a", "/jobs"],
        ["move", "recruiter", "demo-a", `/jobs/job-1/applications/maria-1`],
        ["email", "recruiter", "demo-a", "/jobs"],
        ["gate", "hr_admin", "demo-a", `/jobs/job-1/applications/maria-1`],
        ["form", "evaluator", "demo-a", `/jobs/job-1/applications/maria-1`],
        ["history", "hr_admin", "demo-a", `/jobs/job-1/applications/maria-1`],
        ["document", "hiring_manager", "demo-a", `/jobs/job-1/applications/luis-1`],
        ["notification", "evaluator", "demo-a", "/jobs"],
        ["operations", "hr_admin", "demo-a", "/operations"],
        ["roles", "evaluator2", "demo-a", "/jobs"],
        ["organizations", "recruiter", "demo-b", `/jobs/job-1/applications/maria-1`],
    ])("%s runs as %s in %s and opens %s", (id, login, org, path) => {
        expect(step(id).account.login).toBe(login);
        expect(step(id).account.org).toBe(org);
        expect(step(id).path(IDS)).toBe(path);
    });

    it("leaves the email step to the panel", () => {
        expect(step("email").isDone).toBeUndefined();
        expect(step("email").observes).toBeUndefined();
    });

    describe("not yet", () => {
        it.each([
            ["board", facts({ pathname: "/jobs" })],
            ["board", facts({ pathname: "/jobs/job-2" })],
            ["board", facts({ pathname: "/jobs/job-10" })],
            ["move", facts({ maria: maria("applied") })],
            ["gate", facts({ maria: maria("initial_eval") })],
            ["form", facts({ maria: maria("initial_eval"), mariaSubmissions: [] })],
            ["history", facts({ maria: maria("initial_eval") })],
            ["document", facts({ luis: luis("appointment"), luisDocuments: [] })],
            ["notification", facts({ notifications: [notification("Yuki Tanaka", null)] })],
            ["roles", facts({ pathname: "/jobs/job-1" })],
        ])("%s is not done for %j", (id, given) => {
            expect(step(id).isDone?.(given, IDS)).toBe(false);
        });

        it.each([
            [
                "gate",
                [GATE_REFUSED],
                "a refusal of another application",
                { ...GATE_REFUSED, path: "/api/applications/other/moves" },
            ],
            [
                "gate",
                [GATE_REFUSED],
                "another error code",
                { ...GATE_REFUSED, code: "move.version_conflict" },
            ],
            ["gate", [GATE_REFUSED], "a GET", { ...GATE_REFUSED, method: "GET" }],
            [
                "gate",
                [GATE_REFUSED],
                "a different sub-path",
                { ...GATE_REFUSED, path: `/api/applications/${IDS.mariaId}/moves/x` },
            ],
            ["document", [PREVIEW_OPENED], "a failed download", { ...PREVIEW_OPENED, status: 404 }],
            [
                "document",
                [PREVIEW_OPENED],
                "the document list",
                response({ path: `/api/applications/${IDS.luisId}/documents` }),
            ],
            ["document", [PREVIEW_OPENED], "a POST", { ...PREVIEW_OPENED, method: "POST" }],
            [
                "document",
                [PREVIEW_OPENED],
                "a download with a suffix",
                { ...PREVIEW_OPENED, path: "/api/documents/doc-1/download/x" },
            ],
            [
                "operations",
                [ATTEMPTS_OPENED],
                "the list with a query",
                response({ path: "/api/jobs-queue?limit=50" }),
            ],
            [
                "operations",
                [ATTEMPTS_OPENED],
                "the list with a slash and a query",
                response({ path: "/api/jobs-queue/?limit=50" }),
            ],
            [
                "operations",
                [ATTEMPTS_OPENED],
                "the bare list",
                response({ path: "/api/jobs-queue" }),
            ],
            [
                "operations",
                [ATTEMPTS_OPENED],
                "a failed detail",
                { ...ATTEMPTS_OPENED, status: 404 },
            ],
            [
                "operations",
                [ATTEMPTS_OPENED],
                "a sub-path",
                { ...ATTEMPTS_OPENED, path: "/api/jobs-queue/queue-1/retry" },
            ],
            ["organizations", [MARIA_HIDDEN], "a 200", { ...MARIA_HIDDEN, status: 200 }],
            [
                "organizations",
                [MARIA_HIDDEN],
                "another application",
                { ...MARIA_HIDDEN, path: "/api/applications/other" },
            ],
            [
                "organizations",
                [MARIA_HIDDEN],
                "a sub-path",
                { ...MARIA_HIDDEN, path: `/api/applications/${IDS.mariaId}/documents` },
            ],
            [
                "organizations",
                [MARIA_HIDDEN],
                "a longer id",
                { ...MARIA_HIDDEN, path: `/api/applications/${IDS.mariaId}x` },
            ],
        ])("%s does not observe %#: %s", (id, _good, _name, bad) => {
            expect(step(id).observes?.(bad as ObservedResponse, IDS)).toBe(false);
        });
    });

    describe("done", () => {
        it.each([
            ["board", facts({ pathname: "/jobs/job-1" })],
            ["board", facts({ pathname: "/jobs/job-1/applications/maria-1" })],
            ["move", facts({ maria: maria("initial_eval") })],
            ["gate", facts({ maria: maria("assessment") })],
            ["form", facts({ mariaSubmissions: [submission("initial_eval")] })],
            ["form", facts({ maria: maria("assessment") })],
            ["history", facts({ maria: maria("assessment") })],
            ["document", facts({ luis: luis("not_selected") })],
            ["document", facts({ luis: luis("withdrawn") })],
            [
                "notification",
                facts({
                    notifications: [notification("Yuki Tanaka applied", "2026-12-15T10:00:00Z")],
                }),
            ],
            ["roles", facts({ pathname: "/jobs" })],
        ])("%s is done for %j", (id, given) => {
            expect(step(id).isDone?.(given, IDS)).toBe(true);
        });

        it.each([
            ["gate", GATE_REFUSED],
            ["document", PREVIEW_OPENED],
            ["operations", ATTEMPTS_OPENED],
            ["organizations", MARIA_HIDDEN],
        ])("%s observes %j", (id, observed) => {
            expect(step(id).observes?.(observed, IDS)).toBe(true);
        });

        it.each(["assessment", "ranking", "appointment", "hired", "not_selected"])(
            "a Maria in %s finishes gate, form and history",
            (stage) => {
                const given = facts({ maria: maria(stage) });
                expect(step("gate").isDone?.(given, IDS)).toBe(true);
                expect(step("form").isDone?.(given, IDS)).toBe(true);
                expect(step("history").isDone?.(given, IDS)).toBe(true);
            },
        );

        it("a Maria moved on by an override finishes history", () => {
            const overridden = maria("ranking");
            overridden.history = [
                {
                    id: "h1",
                    from_stage: "initial_eval",
                    from_stage_name: "Initial evaluation",
                    to_stage: "assessment",
                    to_stage_name: "Assessment",
                    actor: null,
                    reason: "Not all criteria marked",
                    gate_overridden: true,
                    at: "2026-12-15T10:00:00Z",
                },
            ];
            expect(step("history").isDone?.(facts({ maria: overridden }), IDS)).toBe(true);
        });

        it("a submission of another stage does not finish form", () => {
            const given = facts({
                maria: maria("initial_eval"),
                mariaSubmissions: [submission("assessment")],
            });
            expect(step("form").isDone?.(given, IDS)).toBe(false);
        });

        it("ignores a query string on the matched request", () => {
            const withQuery = { ...ATTEMPTS_OPENED, path: "/api/jobs-queue/queue-1?x=1" };
            expect(step("operations").observes?.(withQuery, IDS)).toBe(true);
        });

        it("only a read Yuki notification finishes notification", () => {
            const given = facts({
                notifications: [
                    notification("Someone else", "2026-12-15T10:00:00Z"),
                    notification("Yuki Tanaka applied", null),
                ],
            });
            expect(step("notification").isDone?.(given, IDS)).toBe(false);
        });

        it("a title that only contains Yuki Tanaka does not finish notification", () => {
            const given = facts({
                notifications: [notification("New: Yuki Tanaka", "2026-12-15T10:00:00Z")],
            });
            expect(step("notification").isDone?.(given, IDS)).toBe(false);
        });
    });

    describe("isWaiting", () => {
        it("document waits while Luis is in appointment with no documents", () => {
            expect(
                step("document").isWaiting?.(
                    facts({ luis: luis("appointment"), luisDocuments: [] }),
                ),
            ).toBe(true);
        });

        it("document stops waiting once a document exists", () => {
            const documents = [{ id: "d" } as DocumentItem];
            expect(
                step("document").isWaiting?.(
                    facts({ luis: luis("appointment"), luisDocuments: documents }),
                ),
            ).toBe(false);
        });

        it("document does not wait before appointment", () => {
            expect(
                step("document").isWaiting?.(facts({ luis: luis("ranking"), luisDocuments: [] })),
            ).toBe(false);
        });

        it("notification waits while no Yuki notification exists", () => {
            expect(step("notification").isWaiting?.(facts({ notifications: [] }))).toBe(true);
            expect(
                step("notification").isWaiting?.(
                    facts({ notifications: [notification("Other", null)] }),
                ),
            ).toBe(true);
        });

        it("notification stops waiting once Yuki's notification exists", () => {
            expect(
                step("notification").isWaiting?.(
                    facts({ notifications: [notification("Yuki Tanaka applied", null)] }),
                ),
            ).toBe(false);
        });
    });

    it("needs the facts its checks read", () => {
        expect(step("move").needs).toEqual(["maria"]);
        expect(step("form").needs).toEqual(expect.arrayContaining(["maria", "mariaSubmissions"]));
        expect(step("document").needs).toEqual(expect.arrayContaining(["luis", "luisDocuments"]));
        expect(step("notification").needs).toEqual(["notifications"]);
    });
});
