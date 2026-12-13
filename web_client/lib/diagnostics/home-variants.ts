/**
 * The pages of the automatic home test (`/diagnostica/home`): the same App
 * Check token request, on pages that mount different parts of the home.
 *
 * Why: on iPhone Safari (13 Dec 2026) the home never got a token (reCAPTCHA
 * silent for about 30 s, then `recaptcha-error`), while `/diagnostica/app-check`
 * got one in 1 s on the same phone, minutes apart. `without-*` finds one guilty
 * part, `only-*` finds it when there is more than one. `light` has no probe
 * widget of its own, unlike `/diagnostica/app-check`.
 * Temporary: remove with the page once the cause is found.
 */
export const HOME_PARTS = ['hero', 'sequence', 'sections', 'chat'] as const;
export type HomePart = (typeof HOME_PARTS)[number];

export interface HomeVariant {
    id: string;
    parts: readonly HomePart[];
    /** How long to wait for an answer: a working page needs about 1 s. */
    waitMs: number;
}

const without = (part: HomePart): readonly HomePart[] => HOME_PARTS.filter((p) => p !== part);
const SHORT_WAIT_MS = 15_000;

export const HOME_VARIANTS: readonly HomeVariant[] = [
    { id: 'light', parts: [], waitMs: SHORT_WAIT_MS },
    // Long enough to see the error that follows the silence.
    { id: 'full', parts: HOME_PARTS, waitMs: 45_000 },
    { id: 'without-sequence', parts: without('sequence'), waitMs: SHORT_WAIT_MS },
    { id: 'without-chat', parts: without('chat'), waitMs: SHORT_WAIT_MS },
    { id: 'without-hero', parts: without('hero'), waitMs: SHORT_WAIT_MS },
    { id: 'without-sections', parts: without('sections'), waitMs: SHORT_WAIT_MS },
    { id: 'only-hero', parts: ['hero'], waitMs: SHORT_WAIT_MS },
    { id: 'only-sequence', parts: ['sequence'], waitMs: SHORT_WAIT_MS },
    { id: 'only-sections', parts: ['sections'], waitMs: SHORT_WAIT_MS },
    { id: 'only-chat', parts: ['chat'], waitMs: SHORT_WAIT_MS },
];

export const HOME_TEST_PATH = '/diagnostica/home';

export function variantPath(id: string): string {
    return `${HOME_TEST_PATH}/${id}`;
}

/** The variant after `id`, or null after the last one. */
export function nextVariant(id: string): HomeVariant | null {
    const index = HOME_VARIANTS.findIndex((v) => v.id === id);
    return index < 0 ? null : HOME_VARIANTS[index + 1] ?? null;
}
