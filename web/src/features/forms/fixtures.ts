// Form documents copied from the backend seeds (server/openflow/seeds/*/forms/*.json) for tests.

export const scorecardForm = {
    json_schema: {
        type: "object",
        properties: {
            score: { type: "integer", minimum: 1, maximum: 5 },
            signals: {
                type: "array",
                items: {
                    type: "string",
                    enum: ["clear_communication", "structured_thinking", "red_flag"],
                },
                uniqueItems: true,
            },
            notes: { type: "string" },
            recommendation: { type: "string", enum: ["hire", "no_hire"] },
            years: { type: "number" },
            available_from: { type: "string", format: "date" },
        },
        required: ["score"],
        additionalProperties: false,
    },
    ui_schema: {
        notes: { widget: "text", label: "Notes", order: 6 },
        score: { widget: "score_1_5", label: "Overall score", order: 1 },
        signals: { widget: "checklist", label: "Signals", order: 2 },
        recommendation: { widget: "select", label: "Recommendation", order: 3 },
        years: { widget: "number", label: "Years of experience", order: 4 },
        available_from: { widget: "date", label: "Available from", order: 5 },
    },
};

export const qualificationForm = {
    json_schema: {
        type: "object",
        properties: {
            criteria: {
                type: "object",
                properties: {
                    education: { $ref: "#/$defs/pass_fail_reason" },
                    training: { $ref: "#/$defs/pass_fail_reason" },
                },
                required: ["education", "training"],
                additionalProperties: false,
            },
        },
        required: ["criteria"],
        additionalProperties: false,
        $defs: {
            pass_fail_reason: {
                type: "object",
                properties: {
                    status: { enum: ["QUALIFIED", "DISQUALIFIED"] },
                    reason: { type: "string" },
                },
                required: ["status"],
                additionalProperties: false,
            },
        },
    },
    ui_schema: {
        "criteria.education": { widget: "pass_fail_reason", label: "Education", order: 1 },
        "criteria.training": { widget: "pass_fail_reason", label: "Training", order: 2 },
    },
};
