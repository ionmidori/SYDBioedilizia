/**
 * Shape of the App Check diagnostic report (`/diagnostica/app-check` →
 * `POST /api/diagnostics/app-check`), shared by the probe and the route.
 *
 * Why it exists: on iPhone Safari (11 Dec 2026) the reCAPTCHA Enterprise token
 * request never settled, and the backend log could not say where it stopped.
 * The report says it step by step. Technical browser data only: never a token,
 * a key or an IP (the route adds nothing either). Temporary: remove the page,
 * the route and this module once the diagnosis is done.
 */
import { z } from 'zod';

export const STEP_OUTCOMES = ['ok', 'error', 'timeout', 'skipped'] as const;

const short = (max: number) => z.string().max(max);

export const probeStepSchema = z.object({
    name: short(40),
    outcome: z.enum(STEP_OUTCOMES),
    ms: z.number().int().min(0).max(600_000),
    /** Short technical detail: an error code, a count, a token LENGTH. */
    detail: short(200).optional(),
});

export const cspViolationSchema = z.object({
    blockedURI: short(200),
    violatedDirective: short(100),
    effectiveDirective: short(100),
});

export const resourceEntrySchema = z.object({
    /** Origin + path, query dropped (the key and tokens travel in queries). */
    url: short(200),
    ms: z.number().int().min(0).max(600_000),
    transferSize: z.number().int().min(0).optional(),
    responseStatus: z.number().int().min(0).max(999).optional(),
});

export const appCheckReportSchema = z.object({
    reportId: short(16),
    userAgent: short(300),
    language: short(20),
    cookieEnabled: z.boolean(),
    appCheckEnabled: z.boolean(),
    siteKeySet: z.boolean(),
    steps: z.array(probeStepSchema).max(12),
    cspViolations: z.array(cspViolationSchema).max(10),
    resources: z.array(resourceEntrySchema).max(20),
    recaptchaIframes: z.array(short(200)).max(10),
    visibility: z.array(short(40)).max(20),
    totalMs: z.number().int().min(0).max(600_000),
});

/** One page of the automatic home test (`/diagnostica/home`, home-variants.ts). */
export const homeVariantReportSchema = z.object({
    kind: z.literal('home_variant'),
    /** Same for every page of one run: the code shown on screen. */
    runId: short(16),
    variant: short(30),
    /** 2 or more: the page was reloaded (by the browser, or after a `cached` token). */
    attempt: z.number().int().min(1).max(10),
    userAgent: short(300),
    /**
     * `cached`: a token came without an exchange on this page, so reCAPTCHA was
     * not tested. `reloaded`: the browser kept reloading the page (no measure).
     */
    outcome: z.enum(['ok', 'error', 'timeout', 'cached', 'reloaded']),
    detail: short(160),
    /** ms since the page started loading. */
    startedMs: z.number().int().min(0).max(600_000),
    settledMs: z.number().int().min(0).max(600_000),
    longestGapMs: z.number().int().min(0).max(600_000),
    resourceCount: z.number().int().min(0).max(10_000),
    recaptcha: z.array(z.object({
        url: short(200),
        atMs: z.number().int().min(0).max(600_000),
        ms: z.number().int().min(0).max(600_000),
    })).max(8),
    errors: z.array(short(150)).max(5),
    visibility: short(20),
});

export type HomeVariantReport = z.infer<typeof homeVariantReportSchema>;
export type ProbeStep = z.infer<typeof probeStepSchema>;
export type CspViolation = z.infer<typeof cspViolationSchema>;
export type ResourceEntry = z.infer<typeof resourceEntrySchema>;
export type AppCheckReport = z.infer<typeof appCheckReportSchema>;

/** Largest body the route accepts. */
export const MAX_REPORT_BYTES = 8 * 1024;

/** Origin + path of a URL, without query or fragment; the input cut if it is not a URL. */
export function stripQuery(raw: string): string {
    try {
        const url = new URL(raw);
        return `${url.origin}${url.pathname}`.slice(0, 200);
    } catch {
        return raw.split(/[?#]/)[0].slice(0, 200);
    }
}
