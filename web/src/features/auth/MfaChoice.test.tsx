import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders } from "../../test/renderWithProviders";
import { count, errorReply, stubApi, type Reply } from "../../test/stubApi";
import { LoginPage } from "./LoginPage";

const ME = {
    user: { id: "0190a000-0000-7000-8000-000000000001", username: "ada", display_name: "Ada" },
    org: { id: "0190a000-0000-7000-8000-000000000002", name: "Acme", slug: "acme" },
    roles: ["owner"],
    permissions: { "job.view": "all" },
};
const LOGIN = "POST /api/auth/login";
const ANSWER = "POST /api/auth/mfa-choice";
const ASKED = { status: 200, body: { status: "mfa_choice" } };
const SIGNED_IN = { status: 200, body: { status: "signed_in", me: ME } };
const SETUP = {
    status: 200,
    body: {
        status: "mfa_setup",
        secret: "JBSWY3DPEHPK3PXP",
        qr_data_uri: "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=",
    },
};

const ROUTES = [
    { path: "/login", element: <LoginPage /> },
    { path: "/", element: <p>Home page</p> },
    { path: "/jobs", element: <p>Jobs page</p> },
];

const requireRadio = () => screen.getByRole("radio", { name: "Require a code" });
const freeRadio = () => screen.getByRole("radio", { name: "Do not require it" });
const continueButton = () => screen.getByRole("button", { name: "Continue" });

// Signs in as a new organization's owner and waits for the question.
async function openQuestion(replies: (Reply | Promise<Reply>)[], path = "/login") {
    const log = stubApi({ [LOGIN]: [ASKED], [ANSWER]: replies });
    renderWithProviders(ROUTES, path);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Username"), "ada");
    await user.type(screen.getByLabelText("Password"), "correct horse");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByRole("heading", { name: "Protect your account" });
    return { log, user };
}

describe("LoginPage question about MFA", () => {
    afterEach(() => vi.unstubAllGlobals());

    it("preselects nothing, says what follows and focuses the heading", async () => {
        await openQuestion([SIGNED_IN]);
        expect(screen.getByRole("heading", { name: "Protect your account" })).toHaveFocus();
        expect(requireRadio()).not.toBeChecked();
        expect(freeRadio()).not.toBeChecked();
        expect(requireRadio()).toHaveAccessibleDescription(
            "A stolen password alone does not open your account.",
        );
        expect(freeRadio()).toHaveAccessibleDescription(
            "You can still turn it on later on your account page.",
        );
        expect(
            screen.getByText("Afterwards, only another administrator can change this."),
        ).toBeInTheDocument();
    });

    it("sends nothing without a choice", async () => {
        const { log, user } = await openQuestion([SIGNED_IN]);
        await user.click(continueButton());
        expect(screen.getByRole("alert")).toHaveTextContent("Choose one of the two.");
        expect(requireRadio()).toHaveFocus();
        expect(count(log, ANSWER)).toBe(0);
    });

    it("leads to the setup when a code is required", async () => {
        const { log, user } = await openQuestion([SETUP]);
        await user.click(requireRadio());
        await user.click(continueButton());
        expect(
            await screen.findByRole("heading", { name: "Set up your authenticator app" }),
        ).toBeInTheDocument();
        expect(log.find((entry) => entry.key === ANSWER)?.body).toEqual({ required: true });
    });

    it("signs in and follows ?next= when it is not", async () => {
        const { log, user } = await openQuestion([SIGNED_IN], "/login?next=%2Fjobs");
        await user.click(freeRadio());
        await user.click(continueButton());
        expect(await screen.findByText("Jobs page")).toBeInTheDocument();
        expect(log.find((entry) => entry.key === ANSWER)?.body).toEqual({ required: false });
    });

    it("sends a double click once", async () => {
        const { log, user } = await openQuestion([SIGNED_IN]);
        await user.click(freeRadio());
        await user.dblClick(continueButton());
        await screen.findByText("Home page");
        expect(count(log, ANSWER)).toBe(1);
    });

    it("returns to the password when the sign-in timed out", async () => {
        const { user } = await openQuestion([errorReply(401, "auth.login_challenge_invalid")]);
        await user.click(freeRadio());
        await user.click(continueButton());
        expect(
            await screen.findByText("Your sign-in timed out. Enter your password again."),
        ).toBeInTheDocument();
        expect(screen.getByLabelText("Password")).toHaveValue("");
    });

    it("keeps the choice after another failure", async () => {
        const { log, user } = await openQuestion([errorReply(503, "x.down"), SIGNED_IN]);
        await user.click(freeRadio());
        await user.click(continueButton());
        expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.");
        expect(freeRadio()).toBeChecked();
        await waitFor(() => expect(continueButton()).toBeEnabled());
        await user.click(continueButton());
        await screen.findByText("Home page");
        expect(count(log, ANSWER)).toBe(2);
    });

    it("goes back to the password", async () => {
        const { log, user } = await openQuestion([SIGNED_IN]);
        await user.click(screen.getByRole("button", { name: "Back to sign in" }));
        expect(screen.getByLabelText("Password")).toBeInTheDocument();
        expect(count(log, ANSWER)).toBe(0);
    });
});
