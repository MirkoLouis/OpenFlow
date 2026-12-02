import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { FormRenderer } from "./FormRenderer";
import { qualificationForm, scorecardForm } from "./fixtures";

// Renders the scorecard form with the given overrides.
function renderScorecard(props: Partial<Parameters<typeof FormRenderer>[0]> = {}) {
    const onSubmit = vi.fn();
    render(
        <FormRenderer
            jsonSchema={scorecardForm.json_schema}
            uiSchema={scorecardForm.ui_schema}
            onSubmit={onSubmit}
            {...props}
        />,
    );
    return onSubmit;
}

// Renders the qualification (pass_fail_reason) form.
function renderQualification(props: Partial<Parameters<typeof FormRenderer>[0]> = {}) {
    const onSubmit = vi.fn();
    render(
        <FormRenderer
            jsonSchema={qualificationForm.json_schema}
            uiSchema={qualificationForm.ui_schema}
            onSubmit={onSubmit}
            {...props}
        />,
    );
    return onSubmit;
}

describe("FormRenderer", () => {
    it("renders fields sorted by ui order", () => {
        renderScorecard();
        const labels = screen.getAllByTestId("field-label").map((node) => node.textContent);
        expect(labels).toEqual([
            "Overall score",
            "Signals",
            "Recommendation",
            "Years of experience",
            "Available from",
            "Notes",
        ]);
    });

    it("renders score_1_5 as five options and submits the number", async () => {
        const onSubmit = renderScorecard();
        const user = userEvent.setup();
        expect(screen.getAllByRole("radio", { name: /^[1-5]$/ })).toHaveLength(5);
        await user.click(screen.getByRole("radio", { name: "4" }));
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() => expect(onSubmit).toHaveBeenCalled());
        expect(onSubmit.mock.calls[0]?.[0]).toEqual({ score: 4 });
    });

    it("submits text, number, date and select values", async () => {
        const onSubmit = renderScorecard({ defaultValues: { score: 3 } });
        const user = userEvent.setup();
        await user.type(screen.getByLabelText("Notes"), "Strong");
        await user.type(screen.getByLabelText("Years of experience"), "2.5");
        await user.type(screen.getByLabelText("Available from"), "2026-12-24");
        await user.selectOptions(screen.getByLabelText("Recommendation"), "hire");
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() => expect(onSubmit).toHaveBeenCalled());
        expect(onSubmit.mock.calls[0]?.[0]).toEqual({
            score: 3,
            notes: "Strong",
            years: 2.5,
            available_from: "2026-12-24",
            recommendation: "hire",
        });
    });

    it("checklist submits selected items array", async () => {
        const onSubmit = renderScorecard({ defaultValues: { score: 5 } });
        const user = userEvent.setup();
        await user.click(screen.getByRole("checkbox", { name: "clear_communication" }));
        await user.click(screen.getByRole("checkbox", { name: "red_flag" }));
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() => expect(onSubmit).toHaveBeenCalled());
        expect(onSubmit.mock.calls[0]?.[0]).toEqual({
            score: 5,
            signals: ["clear_communication", "red_flag"],
        });
    });

    it("prefills defaultValues", () => {
        renderScorecard({ defaultValues: { score: 2, notes: "Earlier", signals: ["red_flag"] } });
        expect(screen.getByRole("radio", { name: "2" })).toBeChecked();
        expect(screen.getByLabelText("Notes")).toHaveValue("Earlier");
        expect(screen.getByRole("checkbox", { name: "red_flag" })).toBeChecked();
    });

    it("pass_fail_reason requires reason when DISQUALIFIED", async () => {
        const onSubmit = renderQualification();
        const user = userEvent.setup();
        // The reason input stays hidden until the criterion is disqualified.
        expect(screen.queryByLabelText("Education reason")).not.toBeInTheDocument();
        await user.selectOptions(screen.getByLabelText("Education status"), "DISQUALIFIED");
        await user.selectOptions(screen.getByLabelText("Training status"), "QUALIFIED");
        await user.click(screen.getByRole("button", { name: "Save" }));
        expect(await screen.findByText("A reason is required.")).toBeInTheDocument();
        expect(onSubmit).not.toHaveBeenCalled();

        await user.type(screen.getByLabelText("Education reason"), "No degree");
        await user.click(screen.getByRole("button", { name: "Save" }));
        await waitFor(() => expect(onSubmit).toHaveBeenCalled());
        expect(onSubmit.mock.calls[0]?.[0]).toEqual({
            criteria: {
                education: { status: "DISQUALIFIED", reason: "No degree" },
                training: { status: "QUALIFIED" },
            },
        });
    });

    it("maps server field errors to inputs", async () => {
        renderQualification({
            defaultValues: {
                criteria: {
                    education: { status: "DISQUALIFIED", reason: "x" },
                    training: { status: "QUALIFIED" },
                },
            },
            serverErrors: [{ path: "criteria.education.reason", message: "must not be blank" }],
        });
        expect(await screen.findByText("must not be blank")).toBeInTheDocument();
        expect(screen.getByLabelText("Education reason")).toHaveAccessibleDescription(
            "must not be blank",
        );
    });

    it("maps server errors of plain fields", async () => {
        renderScorecard({ serverErrors: [{ path: "score", message: "is a required property" }] });
        expect(await screen.findByText("is a required property")).toBeInTheDocument();
    });

    it("read-only mode disables inputs and hides the save button", () => {
        renderScorecard({ readOnly: true, defaultValues: { score: 4, notes: "Fine" } });
        expect(screen.getByLabelText("Notes")).toBeDisabled();
        expect(screen.getByRole("radio", { name: "4" })).toBeChecked();
        expect(screen.getByRole("radio", { name: "4" })).toBeDisabled();
        expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    });
});
