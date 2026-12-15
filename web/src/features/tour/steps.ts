import type { ObservedResponse } from "../../lib/apiClient";
import type { ApplicationDetail, Submission } from "../application/queries";
import type { SampleLogin } from "../auth/sampleAccounts";
import type { DocumentItem } from "../documents/queries";
import type { NotificationItem } from "../notifications/queries";

// Sample data named in the copy. server/tests/test_demo_tour.py pins these names on the server
// side, so a change to the sample data fails there and not in front of a visitor.
export const DEPED_JOB_TITLE = "DepEd Teacher I";
export const MARIA_NAME = "Maria Santos";
export const LUIS_NAME = "Luis Garcia";
export const YUKI_NAME = "Yuki Tanaka";

// Stage names as the board shows them, pinned by the same server test.
const STAGE_INITIAL_EVALUATION = "Initial evaluation";
const STAGE_ASSESSMENT = "Assessment";
const STAGE_APPOINTMENT = "Appointment";

// Stage keys the checks compare against.
const STAGE_APPLIED = "applied";
const STAGE_INITIAL_EVALUATION_KEY = "initial_eval";
const STAGE_APPOINTMENT_KEY = "appointment";
const STAGES_LEFT = ["not_selected", "withdrawn"];

export interface SampleIds {
    jobId: string;
    mariaId: string;
    luisId: string;
}

export type FactName = "maria" | "mariaSubmissions" | "luis" | "luisDocuments" | "notifications";

// What the signed-in user's queries currently know; a missing fact is not loaded or not allowed.
export interface TourFacts {
    pathname: string;
    maria?: ApplicationDetail;
    mariaSubmissions?: Submission[];
    luis?: ApplicationDetail;
    luisDocuments?: DocumentItem[];
    notifications?: NotificationItem[];
}

// The signed-in sample user a step is done as.
export interface StepAccount {
    login: SampleLogin;
    org: "demo-a" | "demo-b";
    label: string;
}

export interface TourStep {
    id: string;
    title: string;
    account: StepAccount;
    instruction: string;
    why: string;
    doneText: string;
    path: (ids: SampleIds) => string; // "Take me there"
    needs: readonly FactName[];
    isDone?: (facts: TourFacts, ids: SampleIds) => boolean;
    observes?: (response: ObservedResponse, ids: SampleIds) => boolean;
    isWaiting?: (facts: TourFacts) => boolean; // background work still running
}

// Path of an application page, which is where most steps send the visitor.
const applicationPath = (jobId: string, applicationId: string) =>
    `/jobs/${jobId}/applications/${applicationId}`;

// Whether the application has left Applied and Initial evaluation, by any route (override included).
function isPastEvaluation(application: ApplicationDetail | undefined): boolean {
    if (!application) return false;
    const stage = application.current_stage_key;
    return stage !== STAGE_APPLIED && stage !== STAGE_INITIAL_EVALUATION_KEY;
}

// Splits a request path from its query string, so only the path is matched.
const pathOf = (response: ObservedResponse) => response.path.split("?", 1)[0] ?? "";

// Whether a path is `prefix + one non-empty segment + suffix`, with nothing more.
function matchesSegment(path: string, prefix: string, suffix: string): boolean {
    if (!path.startsWith(prefix) || !path.endsWith(suffix)) return false;
    const segment = path.slice(prefix.length, path.length - suffix.length);
    return segment !== "" && !segment.includes("/");
}

// A notification about Yuki Tanaka's application.
const isYukiNotification = (item: NotificationItem) => item.title.startsWith(YUKI_NAME);

const RECRUITER: StepAccount = { login: "recruiter", org: "demo-a", label: "Recruiter" };
const HR_ADMIN: StepAccount = { login: "hr_admin", org: "demo-a", label: "HR admin" };
const EVALUATOR: StepAccount = { login: "evaluator", org: "demo-a", label: "Evaluator" };

export const TOUR_STEPS: readonly TourStep[] = [
    {
        id: "board",
        title: "Open a job board",
        account: RECRUITER,
        instruction: `Open the job "${DEPED_JOB_TITLE}". Its board shows every applicant in the stage they are in.`,
        why: "A job is a posting you hire for. The board is where you see who is in which stage.",
        doneText:
            "You opened a job. Its board has one column for each stage of the hiring process.",
        path: () => "/jobs",
        needs: [],
        isDone: (facts, ids) =>
            facts.pathname === `/jobs/${ids.jobId}` ||
            facts.pathname.startsWith(`/jobs/${ids.jobId}/`),
    },
    {
        id: "move",
        title: "Move an applicant",
        account: RECRUITER,
        instruction: `Open ${MARIA_NAME} and click "${STAGE_INITIAL_EVALUATION}" under Move.`,
        why: "Moving someone to the next stage is the main daily action. Every move is saved in their history.",
        doneText: `${MARIA_NAME} is no longer in Applied. The move is saved in their history.`,
        path: (ids) => applicationPath(ids.jobId, ids.mariaId),
        needs: ["maria"],
        isDone: (facts) =>
            facts.maria !== undefined && facts.maria.current_stage_key !== STAGE_APPLIED,
    },
    {
        id: "email",
        title: "See the email",
        account: RECRUITER,
        instruction: `Click "Open the inbox" below to see the email that ${MARIA_NAME} received.`,
        why: "OpenFlow emails applicants for you. The demo keeps these emails in a local inbox, so none leave your computer. Three in ten sends fail at first and are retried, so the email may take a moment.",
        doneText: "You opened the inbox. That is where the demo collects every email it sends.",
        path: () => "/jobs",
        needs: [],
    },
    {
        id: "gate",
        title: "Meet a gate",
        account: HR_ADMIN,
        instruction: `Open ${MARIA_NAME} and try to move them to "${STAGE_ASSESSMENT}". If they are still in Applied, move them to "${STAGE_INITIAL_EVALUATION}" first.`,
        why: "A gate is a rule a stage must meet before an applicant can leave it. Here, the evaluation must be done first.",
        doneText:
            "A gate keeps an applicant in a stage until its rule is met. Only someone allowed to override it can move them on, and they must give a reason.",
        path: (ids) => applicationPath(ids.jobId, ids.mariaId),
        needs: ["maria"],
        isDone: (facts) => isPastEvaluation(facts.maria),
        observes: (response, ids) =>
            response.method === "POST" &&
            pathOf(response) === `/api/applications/${ids.mariaId}/moves` &&
            response.code === "move.gate_failed",
    },
    {
        id: "form",
        title: "Fill in an evaluation",
        account: EVALUATOR,
        instruction: `Open ${MARIA_NAME}. Set every criterion to QUALIFIED and click Save. The form shows only while they are in "${STAGE_INITIAL_EVALUATION}". If there is no form, they are still in Applied, so go back to step 2.`,
        why: "Evaluators and hiring managers score applicants for the jobs whose team they are on. HR admins can score for every job. The saved form is what the gate checks.",
        doneText:
            "Saved evaluations are what the gate checks. The gate opens only when every criterion is marked QUALIFIED.",
        path: (ids) => applicationPath(ids.jobId, ids.mariaId),
        needs: ["maria", "mariaSubmissions"],
        isDone: (facts) =>
            isPastEvaluation(facts.maria) ||
            (facts.mariaSubmissions ?? []).some(
                (submission) => submission.stage_key === STAGE_INITIAL_EVALUATION_KEY,
            ),
    },
    {
        id: "history",
        title: "Pass the gate and read the history",
        account: HR_ADMIN,
        instruction: `Move ${MARIA_NAME} to "${STAGE_ASSESSMENT}", then read the History section. If the gate still refuses because a criterion was not marked QUALIFIED, use "Override with reason". The history records the override.`,
        why: "The history shows who moved an applicant, when and why. Nothing is removed from it.",
        doneText:
            "The history lists every move with who made it and why. A gate override is marked there.",
        path: (ids) => applicationPath(ids.jobId, ids.mariaId),
        needs: ["maria"],
        isDone: (facts) => isPastEvaluation(facts.maria),
    },
    {
        id: "document",
        title: "Preview a document",
        account: { login: "hiring_manager", org: "demo-a", label: "Hiring manager" },
        instruction: `Open ${LUIS_NAME}, click "${STAGE_APPOINTMENT}" under Move, then click Preview in the Documents section.`,
        why: "Some moves create a document, such as an appointment paper. It is made in the background, so it may take a moment to appear.",
        doneText:
            "Moving someone to Appointment creates a document. Preview opens it, and Download saves it.",
        path: (ids) => applicationPath(ids.jobId, ids.luisId),
        needs: ["luis", "luisDocuments"],
        isDone: (facts) =>
            facts.luis !== undefined && STAGES_LEFT.includes(facts.luis.current_stage_key),
        observes: (response) =>
            response.method === "GET" &&
            response.status === 200 &&
            matchesSegment(pathOf(response), "/api/documents/", "/download"),
        isWaiting: (facts) =>
            facts.luis?.current_stage_key === STAGE_APPOINTMENT_KEY &&
            facts.luisDocuments?.length === 0,
    },
    {
        id: "notification",
        title: "Read a notification",
        account: EVALUATOR,
        instruction: `Click the bell at the top. Open the notification about ${YUKI_NAME}.`,
        why: "People are told when something needs them. The bell shows what is new, and opening one marks it as read.",
        doneText: "The notification is marked as read.",
        path: () => "/jobs",
        needs: ["notifications"],
        isDone: (facts) =>
            (facts.notifications ?? []).some(
                (item) => isYukiNotification(item) && item.read_at !== null,
            ),
        isWaiting: (facts) => !(facts.notifications ?? []).some(isYukiNotification),
    },
    {
        id: "operations",
        title: "Check the background work",
        account: HR_ADMIN,
        instruction:
            'On the Operations page, click the "+" next to a job to see its attempts. Look for a job with more than one attempt. There may be none in this run, so any job will do.',
        why: "Emails and documents are made by a background worker. A failed job is tried again, and each try is listed here.",
        doneText: "You opened the attempts of a job.",
        path: () => "/operations",
        needs: [],
        observes: (response) =>
            response.method === "GET" &&
            response.status === 200 &&
            matchesSegment(pathOf(response), "/api/jobs-queue/", ""),
    },
    {
        id: "roles",
        title: "See what a role cannot do",
        account: { login: "evaluator2", org: "demo-a", label: "Evaluator 2" },
        instruction: "Open the Jobs page. You will see no jobs.",
        why: "Evaluator 2 has the same role as the Evaluator from before, but is not on any job's team. Roles say what a person may do, and teams say where.",
        doneText: "The list is empty. Same role, different team, different view.",
        path: () => "/jobs",
        needs: [],
        isDone: (facts) => facts.pathname === "/jobs",
    },
    {
        id: "organizations",
        title: "Stay inside your organization",
        account: { login: "recruiter", org: "demo-b", label: "Recruiter of Demo B" },
        instruction: `Open the page of ${MARIA_NAME}'s application. It belongs to Demo A, and you are in Demo B.`,
        why: "Each organization sees only its own data. The page answers as if it does not exist.",
        doneText: "The page was not found. Demo B cannot see Demo A's data.",
        path: (ids) => applicationPath(ids.jobId, ids.mariaId),
        needs: [],
        observes: (response, ids) =>
            response.method === "GET" &&
            response.status === 404 &&
            pathOf(response) === `/api/applications/${ids.mariaId}`,
    },
];
