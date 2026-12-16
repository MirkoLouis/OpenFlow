import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router";
import { subscribeToResponses } from "../../lib/apiClient";
import { useApplication, useSubmissions } from "../application/queries";
import { sampleUsername } from "../auth/sampleAccounts";
import { useMe } from "../auth/useMe";
import { SessionLostError, forgetSession, useSwitchUser } from "../auth/useSwitchUser";
import { useApplicationDocuments } from "../documents/queries";
import { useJobs } from "../jobs/queries";
import { useNotifications } from "../notifications/queries";
import type { DemoInfo } from "./demoInfo";
import { loadProgress, saveProgress, type TourProgress } from "./progress";
import { beginTour } from "./startTour";
import {
    DEPED_JOB_TITLE,
    TOUR_STEPS,
    type FactName,
    type SampleIds,
    type StepAccount,
    type TourFacts,
    type TourStep,
} from "./steps";
import { cancelStepFocus, requestStepFocus } from "./stepFocus";
import {
    SWITCH_FAILURE_STATE_KEY,
    describeSwitchFailure,
    type SwitchFailure,
} from "./switchFailure";

const POLL_INTERVAL_MS = 3000;
const NO_IDS: SampleIds = { jobId: "", mariaId: "", luisId: "" };

// Everything the panel needs: the saved progress, derived state and the actions on it.
export interface TourState {
    progress: TourProgress | null;
    step: TourStep | undefined; // undefined before the start and on the closing page
    stepNumber: number;
    isStepDone: boolean;
    isWrongUser: boolean;
    isWaiting: boolean;
    wasReset: boolean;
    isSwitching: boolean;
    failure: SwitchFailure | null;
    currentUserName: string;
    focusToken: number; // changes when the heading should take focus
    actions: {
        start: () => void;
        continueAs: () => void;
        takeMeThere: () => void;
        next: () => void;
        back: () => void;
        skip: () => void;
        goTo: (index: number) => void;
        setCollapsed: (collapsed: boolean) => void;
        inboxOpened: () => void;
    };
}

// The tour's brain: progress in storage, checks of the current step and the user switches.
export function useTour(demo: DemoInfo): TourState {
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const { pathname } = useLocation();
    const switchUser = useSwitchUser();
    const { data: me } = useMe();
    const [progress, setProgress] = useState<TourProgress | null>(loadProgress);
    const progressRef = useRef(progress);
    const [isPolling, setIsPolling] = useState(false);
    const [isSwitching, setIsSwitching] = useState(false);
    const switchingRef = useRef(false);
    const [failure, setFailure] = useState<SwitchFailure | null>(null);
    const [focusToken, setFocusToken] = useState(0);

    // Every change goes to storage at once, so whatever mounts next reads the same progress.
    const commit = useCallback((next: TourProgress | null) => {
        progressRef.current = next;
        setProgress(next);
        saveProgress(next);
    }, []);
    const update = useCallback(
        (change: (current: TourProgress) => TourProgress) => {
            if (progressRef.current) commit(change(progressRef.current));
        },
        [commit],
    );

    const step = progress ? TOUR_STEPS[progress.current] : undefined;
    const isStepDone = !!progress && !!step && progress.done.includes(step.id);
    const isSignedInAsStep = !!step && !!me && isAccount(me, step.account);
    // Facts and responses count only for the step's own user, and only until it is done.
    const isChecking = !!progress && !!step && isSignedInAsStep && !isStepDone;
    const ids = progress?.ids ?? NO_IDS;

    const wants = (fact: FactName) => isChecking && (step?.needs.includes(fact) ?? false);
    const refetchInterval = isPolling ? POLL_INTERVAL_MS : undefined;
    const maria = useApplication(ids.mariaId, { enabled: wants("maria"), refetchInterval });
    const mariaSubmissions = useSubmissions(ids.mariaId, {
        enabled: wants("mariaSubmissions"),
        refetchInterval,
    });
    const luis = useApplication(ids.luisId, { enabled: wants("luis"), refetchInterval });
    const luisDocuments = useApplicationDocuments(ids.luisId, true, {
        enabled: wants("luisDocuments"),
        refetchInterval,
    });
    const notifications = useNotifications({ enabled: wants("notifications"), refetchInterval });
    const jobs = useJobs({ enabled: !!progress && me?.org.slug === "demo-a" });

    const facts: TourFacts = {
        pathname,
        maria: wants("maria") ? maria.data : undefined,
        mariaSubmissions: wants("mariaSubmissions") ? mariaSubmissions.data : undefined,
        luis: wants("luis") ? luis.data : undefined,
        luisDocuments: wants("luisDocuments") ? luisDocuments.data : undefined,
        notifications: wants("notifications") ? notifications.data?.items : undefined,
    };
    const isWaiting = isChecking && step?.isWaiting?.(facts) === true;
    // Polling follows the waiting state one render later, because the checks read the polled data.
    if (isPolling !== isWaiting) setIsPolling(isWaiting);

    const isFinished = isChecking && step?.isDone?.(facts, ids) === true;
    const wasReset =
        !!progress &&
        me?.org.slug === "demo-a" &&
        (jobs.data ?? []).some(
            (job) => job.title === DEPED_JOB_TITLE && job.id !== progress.ids.jobId,
        );

    // Records a step as done; harmless when it already is.
    const markDone = useCallback(
        (stepId: string) =>
            update((current) =>
                current.done.includes(stepId)
                    ? current
                    : { ...current, done: [...current.done, stepId] },
            ),
        [update],
    );

    const stepId = step?.id;
    useEffect(() => {
        if (isFinished && stepId) markDone(stepId);
    }, [isFinished, stepId, markDone]);

    const observes = step?.observes;
    useEffect(() => {
        if (!isChecking || !observes || !stepId) return;
        return subscribeToResponses((response) => {
            if (observes(response, ids)) markDone(stepId);
        });
    }, [isChecking, observes, stepId, ids, markDone]);

    // Runs a switch once at a time; a failure becomes a message and leaves the panel usable.
    const runSwitch = async (account: StepAccount, work: () => Promise<void>) => {
        if (switchingRef.current) return;
        switchingRef.current = true;
        setIsSwitching(true);
        setFailure(null);
        // Another user gets a new panel (keyed by user id), which takes focus when it mounts;
        // the same user keeps this panel, which is asked directly.
        const isNewPanel = me?.user.username !== sampleUsername(account.login, account.org);
        if (isNewPanel) requestStepFocus();
        try {
            await work();
            if (!isNewPanel) setFocusToken((token) => token + 1);
        } catch (error) {
            cancelStepFocus();
            handleSwitchFailure(error, describeSwitchFailure(error, account.label));
        } finally {
            switchingRef.current = false;
            setIsSwitching(false);
        }
    };

    // A lost session cannot be shown in a panel for a user who is gone: go to the login card.
    const handleSwitchFailure = (error: unknown, message: SwitchFailure) => {
        if (!(error instanceof SessionLostError)) {
            setFailure(message);
            return;
        }
        forgetSession(queryClient);
        void navigate("/login", { replace: true, state: { [SWITCH_FAILURE_STATE_KEY]: message } });
    };

    // Moves to another step and asks for focus, because the clicked button is gone afterwards.
    const goTo = (index: number) => {
        setFocusToken((token) => token + 1);
        update((current) => ({
            ...current,
            current: Math.max(0, Math.min(index, TOUR_STEPS.length)),
        }));
    };
    const move = (by: number) => {
        setFocusToken((token) => token + 1);
        update((current) => ({
            ...current,
            current: Math.max(0, Math.min(current.current + by, TOUR_STEPS.length)),
        }));
    };

    return {
        progress,
        step,
        stepNumber: (progress?.current ?? 0) + 1,
        isStepDone,
        isWrongUser: !!step && !isSignedInAsStep,
        isWaiting: isWaiting && !isStepDone,
        wasReset,
        isSwitching,
        failure,
        currentUserName: me?.user.display_name ?? "",
        focusToken,
        actions: {
            start: () =>
                void runSwitch(TOUR_STEPS[0]!.account, () =>
                    beginTour(switchUser, demo.password, commit),
                ),
            continueAs: () => {
                if (!step || !progress) return;
                const target = step.path(progress.ids);
                void runSwitch(step.account, () =>
                    switchUser(
                        {
                            username: sampleUsername(step.account.login, step.account.org),
                            password: demo.password,
                        },
                        target,
                    ),
                );
            },
            takeMeThere: () => {
                if (step && progress) void navigate(step.path(progress.ids));
            },
            next: () => move(1),
            back: () => move(-1),
            skip: () => move(1),
            goTo,
            setCollapsed: (collapsed) => update((current) => ({ ...current, collapsed })),
            inboxOpened: () => {
                if (step?.id === "email") markDone(step.id);
            },
        },
    };
}

// Whether the signed-in user is exactly this step's sample user, in its organization.
function isAccount(
    me: { user: { username: string }; org: { slug: string } },
    account: StepAccount,
): boolean {
    return (
        me.user.username === sampleUsername(account.login, account.org) &&
        me.org.slug === account.org
    );
}
