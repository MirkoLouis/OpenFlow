import type { useSwitchUser } from "../auth/useSwitchUser";
import { sampleEmail } from "../auth/sampleAccounts";
import { newProgress, type TourProgress } from "./progress";
import { SampleDataMissingError, findSampleData } from "./sampleData";

type SwitchUser = ReturnType<typeof useSwitchUser>;

// Signs in as the recruiter and opens /jobs. The ids are found, and the fresh progress handed to
// onReady, before the new session starts, so whatever mounts next already finds it saved.
export async function beginTour(
    switchUser: SwitchUser,
    password: string,
    onReady: (progress: TourProgress) => void,
): Promise<void> {
    await switchUser({ email: sampleEmail("recruiter"), password }, "/jobs", async () => {
        const ids = await findSampleData();
        if (!ids) throw new SampleDataMissingError();
        onReady(newProgress(ids));
    });
}
