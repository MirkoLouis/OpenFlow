import type { useSwitchUser } from "../auth/useSwitchUser";
import { sampleUsername } from "../auth/sampleAccounts";
import { loadProgress, newProgress, type TourProgress } from "./progress";
import { SampleDataMissingError, findSampleData } from "./sampleData";
import { TOUR_STEPS } from "./steps";

type SwitchUser = ReturnType<typeof useSwitchUser>;

// Whether saved progress is unfinished, so a visitor can pick it up again.
export function hasUnfinishedProgress(): boolean {
    const saved = loadProgress();
    return saved !== null && saved.current < TOUR_STEPS.length;
}

// Signs in as the recruiter and opens /jobs. Saved progress is kept when it is unfinished and
// belongs to the sample data just found; otherwise the tour starts fresh. The progress goes to
// onReady before the new session starts, so whatever mounts next already finds it saved.
export async function beginTour(
    switchUser: SwitchUser,
    password: string,
    onReady: (progress: TourProgress) => void,
): Promise<void> {
    await switchUser({ username: sampleUsername("recruiter"), password }, "/jobs", async () => {
        const ids = await findSampleData();
        if (!ids) throw new SampleDataMissingError();
        const saved = loadProgress();
        const keep =
            saved !== null &&
            saved.current < TOUR_STEPS.length &&
            saved.ids.jobId === ids.jobId &&
            saved.ids.mariaId === ids.mariaId &&
            saved.ids.luisId === ids.luisId;
        onReady(keep ? saved : newProgress(ids));
    });
}
