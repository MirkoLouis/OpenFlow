// Sample users seeded by `openflow seed-demo`; keys are logins, labels mirror display names.
export type SampleLogin =
    "owner" | "hr_admin" | "recruiter" | "hiring_manager" | "evaluator" | "viewer" | "evaluator2";

export const SAMPLE_ACCOUNTS: ReadonlyArray<{ key: SampleLogin; label: string }> = [
    { key: "owner", label: "Owner" },
    { key: "hr_admin", label: "HR admin" },
    { key: "recruiter", label: "Recruiter" },
    { key: "hiring_manager", label: "Hiring manager" },
    { key: "evaluator", label: "Evaluator" },
    { key: "viewer", label: "Viewer" },
    // On no job team: sees no assigned jobs and gets no notifications.
    { key: "evaluator2", label: "Evaluator 2" },
];

// Username of a sample user (`<login>@<org>.test`); the first demo org by default.
export function sampleUsername(key: SampleLogin, org: "demo-a" | "demo-b" = "demo-a"): string {
    return `${key}@${org}.test`;
}
