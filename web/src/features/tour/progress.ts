import { z } from "zod";
import type { SampleIds } from "./steps";
import { TOUR_STEPS } from "./steps";

export interface TourProgress {
    version: 1;
    ids: SampleIds;
    current: number; // TOUR_STEPS.length is the closing page
    done: string[];
    collapsed: boolean;
}

const STORAGE_KEY = "openflow.tour";
const STEP_IDS: readonly string[] = TOUR_STEPS.map((step) => step.id);

// Stored text is untrusted: anything that could break the panel later is rejected here.
const progressSchema = z.object({
    version: z.literal(1),
    ids: z.object({
        jobId: z.string().min(1),
        mariaId: z.string().min(1),
        luisId: z.string().min(1),
    }),
    current: z.number().int().min(0).max(TOUR_STEPS.length),
    done: z
        .array(z.string().refine((id) => STEP_IDS.includes(id)))
        .refine((ids) => new Set(ids).size === ids.length),
    collapsed: z.boolean(),
});

// A fresh tour for one set of sample data.
export function newProgress(ids: SampleIds): TourProgress {
    return { version: 1, ids, current: 0, done: [], collapsed: false };
}

// Last progress passed to saveProgress, for when storage cannot be trusted (a remount of the
// panel would otherwise lose it). Working storage stays the source of truth.
let lastSaved: TourProgress | null = null;
let lastSaveFailed = false;

// Reads the saved progress; null when absent or corrupt. Blocked storage falls back to the copy.
export function loadProgress(): TourProgress | null {
    // The last write did not reach storage: the copy is newer than whatever is stored.
    if (lastSaveFailed) return lastSaved;
    let stored: string | null;
    try {
        stored = localStorage.getItem(STORAGE_KEY);
    } catch {
        // Reading is blocked: the copy is all there is.
        return lastSaved;
    }
    if (stored === null) return null;
    try {
        const parsed = progressSchema.safeParse(JSON.parse(stored));
        return parsed.success ? parsed.data : null;
    } catch {
        // Text that is not JSON: the tour starts fresh.
        return null;
    }
}

// Saves the progress, or removes it for null; never throws, because the tour must not break the app.
export function saveProgress(progress: TourProgress | null): void {
    lastSaved = progress;
    lastSaveFailed = false;
    try {
        if (progress === null) {
            localStorage.removeItem(STORAGE_KEY);
            return;
        }
        localStorage.setItem(STORAGE_KEY, JSON.stringify(progress));
    } catch {
        // Full or blocked storage: the copy keeps the progress until the page closes.
        lastSaveFailed = progress !== null;
    }
}
