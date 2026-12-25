/**
 * Maps a raw error message (backend error text, HTTP status embedded as a
 * substring) to a user-facing Italian message and whether a retry action
 * should be offered.
 *
 * Pure — no React, no timers — so the mapping table is unit-testable without
 * mounting ChatWidget. The caller owns the `setTimeout(…, 0)` deferral and
 * the `error` effect dependency.
 */
import { APP_CHECK_FAILED_MESSAGE } from '@/lib/app-check-message';

export interface MappedChatError {
    message: string;
    retryable: boolean;
    /** The chat on screen is in pause: the user can open it again. */
    canReopen?: boolean;
}

/** Body of an error from the /api/chat proxy: `{ error_code, message }`. */
export interface ChatErrorBody {
    error_code?: string;
    message?: string;
}

/** The proxy's JSON error body in `raw`, or null when it is plain text. */
export function readErrorBody(raw: string | undefined): ChatErrorBody | null {
    if (!raw?.startsWith('{')) return null;
    try {
        const parsed: unknown = JSON.parse(raw);
        return parsed && typeof parsed === 'object' ? (parsed as ChatErrorBody) : null;
    } catch {
        return null;
    }
}

/** The turn went to a chat that is no longer the user's (Phase 139): retrying it
 *  as it is gets the same refusal. */
export const CHAT_MOVED_CODES: ReadonlySet<string> = new Set(['CHAT_MERGED', 'USER_CHAT_MISMATCH']);

/** The user opened another chat: this one is in pause until they open it again. */
export const CHAT_FROZEN_CODE = 'CHAT_FROZEN';

/** A daily allowance used up (SYD-SEC-03: chat messages a day): the backend's text
 *  says what and when it renews ("Riprova domani dopo le 09:10"), never "a minute". */
const DAILY_LIMIT_CODE = 'QUOTA_EXCEEDED';
/** The quota store could not answer: a short wait helps, the text says so. */
const QUOTA_UNAVAILABLE_CODE = 'QUOTA_UNAVAILABLE';

export function mapErrorToMessage(rawMessage: string | undefined): MappedChatError {
    const body = readErrorBody(rawMessage);
    if (body?.message && body.error_code && CHAT_MOVED_CODES.has(body.error_code)) {
        return { message: body.message, retryable: false };
    }
    if (body?.error_code === CHAT_FROZEN_CODE) {
        return { message: 'Hai aperto un\'altra chat: questa è in pausa. Riaprila per continuare qui.', retryable: false, canReopen: true };
    }
    if (body?.message && body.error_code === DAILY_LIMIT_CODE) {
        return { message: body.message, retryable: false };
    }
    if (body?.message && body.error_code === QUOTA_UNAVAILABLE_CODE) {
        return { message: body.message, retryable: true };
    }
    if (body?.error_code === 'APP_CHECK_FAILED') {
        // The backend's own text is technical English ("Missing App Check token").
        return { message: APP_CHECK_FAILED_MESSAGE, retryable: true };
    }
    const msg = body?.message || rawMessage || '';
    const lower = msg.toLowerCase();

    if (msg.includes('429') || lower.includes('quota') || lower.includes('rate limit')) {
        return { message: 'Hai raggiunto il limite di richieste. Riprova tra qualche minuto.', retryable: false };
    }
    if (msg.includes('401') || lower.includes('auth')) {
        return { message: 'Sessione scaduta. Ricarica la pagina per continuare.', retryable: false };
    }
    if (msg.includes('503') || msg.includes('502')) {
        return { message: 'Il servizio è temporaneamente non disponibile. Riprova tra poco.', retryable: true };
    }
    return { message: msg || 'Si è verificato un errore. Riprova.', retryable: true };
}
