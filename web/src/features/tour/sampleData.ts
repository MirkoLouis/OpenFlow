import { apiClient } from "../../lib/apiClient";
import type { Board } from "../board/queries";
import type { Job } from "../jobs/queries";
import { DEPED_JOB_TITLE, LUIS_NAME, MARIA_NAME, type SampleIds } from "./steps";

// The commands that give a visitor fresh sample data (also on the closing page and in the README).
export const RESET_COMMANDS = ["rm -rf .demo-data", "nix run .#demo"] as const;

// Thrown when the sample job or people the tour names are not there (an old .demo-data).
export class SampleDataMissingError extends Error {
    constructor() {
        super("The sample data the tour needs is missing.");
        this.name = "SampleDataMissingError";
    }
}

// Finds the sample job and its two applicants as the signed-in user sees them; null if any is missing.
export async function findSampleData(): Promise<SampleIds | null> {
    const jobs = await apiClient.get<Job[]>("/api/jobs");
    const job = jobs.find((candidate) => candidate.title === DEPED_JOB_TITLE);
    if (!job) return null;
    const board = await apiClient.get<Board>(`/api/jobs/${job.id}/board`);
    const cards = board.columns.flatMap((column) => column.applications);
    const maria = cards.find((card) => card.candidate_name === MARIA_NAME);
    const luis = cards.find((card) => card.candidate_name === LUIS_NAME);
    if (!maria || !luis) return null;
    return { jobId: job.id, mariaId: maria.id, luisId: luis.id };
}
