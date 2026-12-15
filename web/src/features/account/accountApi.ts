import { z } from "zod";
import { apiClient } from "../../lib/apiClient";
import { parseWith, qrDataUriSchema } from "../auth/authApi";

// Mirrors server MfaStatusResponse (server/openflow/schemas/auth.py).
const statusSchema = z.object({
    enabled: z.boolean(),
    required: z.boolean(),
    recovery_codes_left: z.number(),
});
const enrollmentSchema = z.object({ secret: z.string(), qr_data_uri: qrDataUriSchema });
const recoveryCodesSchema = z.object({ recovery_codes: z.array(z.string()) });

export type MfaStatus = z.infer<typeof statusSchema>;
export type Enrollment = z.infer<typeof enrollmentSchema>;

// The only cached answer of this page; keys, codes and passwords never enter a cache.
export const MFA_STATUS_KEY = ["mfa-status"] as const;

// What the user types again before a change; no code while there is no authenticator.
export interface StepUp {
    password: string;
    code?: string;
}

// Loads whether MFA is on, whether it must be, and how many recovery codes are left.
export async function fetchMfaStatus(): Promise<MfaStatus> {
    return parseWith(statusSchema, await apiClient.get<unknown>("/api/auth/mfa"));
}

// Starts turning MFA on or replacing the authenticator; nothing changes until it is confirmed.
export async function startEnrollment(stepUp: StepUp): Promise<Enrollment> {
    const payload = await apiClient.post<unknown>("/api/auth/mfa/enrollment", stepUp);
    return parseWith(enrollmentSchema, payload);
}

// Confirms the new authenticator with its first code; the recovery codes come only this once.
export async function confirmEnrollment(code: string): Promise<string[]> {
    const payload = await apiClient.post<unknown>("/api/auth/mfa/enrollment/confirm", { code });
    return parseWith(recoveryCodesSchema, payload).recovery_codes;
}

// Replaces all recovery codes; the new ones come only this once.
export async function createRecoveryCodes(stepUp: StepUp): Promise<string[]> {
    const payload = await apiClient.post<unknown>("/api/auth/mfa/recovery-codes", stepUp);
    return parseWith(recoveryCodesSchema, payload).recovery_codes;
}

// Turns MFA off; the server refuses it for a role that needs it.
export async function turnOff(stepUp: StepUp): Promise<void> {
    await apiClient.post<void>("/api/auth/mfa/disable", stepUp);
}
