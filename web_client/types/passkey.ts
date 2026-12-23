import { z } from 'zod';

/** Golden Sync mirror of `PasskeySummary` in `backend_python/src/schemas/passkey.py`. */
export const PasskeySummarySchema = z.object({
    id: z.string(),
    /** `null` on passkeys registered before these fields existed. */
    device_name: z.string().nullable(),
    created_at: z.string().nullable(),
    last_used_at: z.string().nullable(),
});

export type PasskeySummary = z.infer<typeof PasskeySummarySchema>;

/** Golden Sync mirror of `PasskeyListResponse` in the same file. */
export const PasskeyListResponseSchema = z.object({
    passkeys: z.array(PasskeySummarySchema),
});

export type PasskeyListResponse = z.infer<typeof PasskeyListResponseSchema>;
