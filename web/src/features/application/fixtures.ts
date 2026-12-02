import { scorecardForm } from "../forms/fixtures";

// Test data shaped like the backend responses (ApplicationDetailOut, MeResponse, SubmissionOut).

export const jobFixture = {
    id: "job-1",
    title: "Software Engineer",
    department: "Engineering",
    location: "Remote",
    headcount: 2,
    status: "open",
    pipeline_version_id: "pv-1",
    opens_at: null,
    closes_at: null,
    created_by: null,
    created_at: "2026-11-01T00:00:00Z",
};

export const applicationFixture = {
    id: "app-1",
    version: 3,
    current_stage_key: "screening",
    current_stage_name: "Screening",
    job: jobFixture,
    candidate: {
        id: "cand-1",
        full_name: "Grace Hopper",
        email: "grace@example.test",
        phone: null,
        created_by: null,
        created_at: "2026-11-02T00:00:00Z",
    },
    history: [
        {
            id: "t-1",
            from_stage: null,
            from_stage_name: null,
            to_stage: "applied",
            to_stage_name: "Applied",
            actor: { id: "u-1", display_name: "Rita Recruiter" },
            reason: null,
            gate_overridden: false,
            at: "2026-11-02T10:00:00Z",
        },
        {
            id: "t-2",
            from_stage: "applied",
            from_stage_name: "Applied",
            to_stage: "screening",
            to_stage_name: "Screening",
            actor: { id: "u-1", display_name: "Rita Recruiter" },
            reason: "Looks promising",
            gate_overridden: true,
            at: "2026-11-03T10:00:00Z",
        },
    ],
    allowed_moves: [
        { to_stage: "interview", name: "Interview", requires_reason: false, gate_ok: true },
        { to_stage: "not_selected", name: "Not selected", requires_reason: true, gate_ok: null },
    ],
    current_form: { key: "screen", ...scorecardForm },
};

// A /me payload with the given permission keys (all scoped "all").
export function meFixture(permissionKeys: string[] = []) {
    return {
        user: { id: "u-1", email: "rita@demo.test", display_name: "Rita Recruiter" },
        org: { id: "org-1", name: "Demo Org", slug: "demo" },
        roles: ["recruiter"],
        permissions: Object.fromEntries(permissionKeys.map((key) => [key, "all"])),
    };
}

// An error body in the backend's shape.
export function errorBody(code: string, details: unknown = null) {
    return { error: { code, message: code, details } };
}
