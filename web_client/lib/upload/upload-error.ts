/**
 * Turns a failed upload response into something the user can act on.
 *
 * The backend answers a used-up quota with a 429 whose `message` already says
 * when to retry ("... Riprova domani dopo le 09:10."), and a quota store that
 * cannot answer with a 503. Both messages are written for users, so they are
 * shown as they are; every other body is English/technical and is replaced by
 * Italian text keyed on the status.
 *
 * Pure — no React — so the mapping is unit-testable on its own.
 */
import { APP_CHECK_FAILED_MESSAGE } from '@/lib/app-check-message';

export interface UploadFailure {
    /** User-facing, Italian. */
    message: string;
    /** Backend `error_code`, when the body carried one. */
    code?: string;
    /** Whether offering a retry button makes sense. */
    retryable: boolean;
}

/**
 * Codes whose backend `message` is written for users and is shown verbatim.
 * The PDF ones say why and how to reach SYD (DOCUMENT_REJECTED names no
 * filter: its reason stays generic on the backend).
 */
const USER_FACING_CODES = new Set([
    'QUOTA_EXCEEDED',
    'QUOTA_UNAVAILABLE',
    'FEATURE_NOT_AVAILABLE',
    'DOCUMENT_REJECTED',
    'DOCUMENT_NOT_SCANNABLE',
    'DOCUMENT_SCAN_UNAVAILABLE',
    'DOCUMENT_TOO_LARGE',
    'IMAGE_TOO_LARGE',
    'CHAT_FROZEN',
    'FILE_METADATA_SAVE_FAILED',
    'UPLOAD_SESSION_EXPIRED',
    'UPLOAD_SESSION_NOT_FOUND',
]);

/** Every refusal of a file says how to get help (owner, 20 Dec 2026). */
export const CONTACT_SYD = 'Se ti serve aiuto, contatta SYD Bioedilizia.';

const GENERIC: UploadFailure = { message: 'Caricamento non riuscito. Riprova.', retryable: true };

function readBody(responseText: string): { code?: string; message?: string } {
    try {
        const parsed: unknown = JSON.parse(responseText);
        if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return {};
        const { error_code, message } = parsed as Record<string, unknown>;
        return {
            code: typeof error_code === 'string' ? error_code : undefined,
            message: typeof message === 'string' && message.trim() ? message : undefined,
        };
    } catch {
        return {};
    }
}

export function parseUploadError(status: number, responseText: string): UploadFailure {
    const { code, message } = readBody(responseText);
    const shown = code && USER_FACING_CODES.has(code) ? message : undefined;

    if (status === 429) {
        if (code === 'QUOTA_EXCEEDED') {
            // Retrying cannot help before the allowance renews.
            return { message: shown ?? 'Hai raggiunto il limite di caricamenti. Riprova più tardi.', code, retryable: false };
        }
        return { message: 'Troppe richieste. Riprova tra poco.', code, retryable: true };
    }
    if (status === 503) {
        return {
            message: shown ?? 'Servizio momentaneamente non disponibile. Riprova tra qualche minuto.',
            code,
            retryable: true,
        };
    }
    if (status === 413) {
        return { message: shown ?? `Il file è troppo grande. ${CONTACT_SYD}`, code, retryable: false };
    }
    if (status === 401) return { message: 'Sessione scaduta. Ricarica la pagina e riprova.', code, retryable: false };
    if (status === 403) {
        if (code === 'APP_CHECK_FAILED') {
            // A transient security token problem, not a permission one: a retry
            // fetches a fresh token.
            return { message: APP_CHECK_FAILED_MESSAGE, code, retryable: true };
        }
        return {
            message: shown ?? 'Non hai i permessi per caricare file in questo progetto.',
            code,
            retryable: false,
        };
    }
    if (status === 409) {
        return {
            message: shown ?? 'Questo progetto è momentaneamente in pausa. Riaprilo per continuare.',
            code,
            retryable: false,
        };
    }
    if (status === 410) {
        return {
            message: shown ?? 'La sessione di caricamento è scaduta. Riprova.',
            code,
            retryable: true,
        };
    }
    if (status === 400 || status === 415 || status === 422) {
        return { message: shown ?? `File non valido o non supportato. ${CONTACT_SYD}`, code, retryable: false };
    }
    if (status === 502 && shown) {
        return { message: shown, code, retryable: true };
    }
    return { ...GENERIC, code };
}

/** The request never got a response (offline, DNS, CORS, dropped connection). */
export function networkUploadFailure(): UploadFailure {
    return { message: 'Connessione interrotta. Controlla la rete e riprova.', retryable: true };
}

/** Carries an `UploadFailure` through a rejected promise. */
export class UploadError extends Error {
    readonly failure: UploadFailure;

    constructor(failure: UploadFailure) {
        super(failure.message);
        this.name = 'UploadError';
        this.failure = failure;
    }
}
