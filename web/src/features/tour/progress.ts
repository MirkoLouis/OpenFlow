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

// Reads the saved progress; null when absent, corrupt or when storage is blocked.
export function loadProgress(): TourProgress | null {
    try {
        const stored = localStorage.getItem(STORAGE_KEY);
        if (stored === null) return null;
        const parsed = progressSchema.safeParse(JSON.parse(stored));
        return parsed.success ? parsed.data : null;
    } catch {
        // Blocked storage or text that is not JSON: the tour starts fresh.
        return null;
    }
}

// Saves the progress, or removes it for null; never throws, because the tour must not break the app.
export function saveProgress(progress: TourProgress | null): void {
    try {
        if (progress === null) {
            localStorage.removeItem(STORAGE_KEY);
            return;
        }
        localStorage.setItem(STORAGE_KEY, JSON.stringify(progress));
    } catch {
        // Full or blocked storage: progress lasts only until the page closes.
    }
}
