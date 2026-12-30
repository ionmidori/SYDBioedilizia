import { CONTACT_SYD, networkUploadFailure, parseUploadError, UploadError } from '../upload-error';

const body = (payload: unknown) => JSON.stringify(payload);

describe('parseUploadError', () => {
    describe('quota exceeded (429 QUOTA_EXCEEDED)', () => {
        const quota = body({
            error_code: 'QUOTA_EXCEEDED',
            message: 'Hai raggiunto il limite giornaliero di caricamenti video. Riprova domani dopo le 09:10.',
            detail: { tool_name: 'upload_video', reset_at: '2026-10-17T07:10:00+00:00', period: 'daily' },
        });

        it('shows the backend message, which says when to retry', () => {
            const failure = parseUploadError(429, quota);
            expect(failure.message).toBe(
                'Hai raggiunto il limite giornaliero di caricamenti video. Riprova domani dopo le 09:10.'
            );
            expect(failure.code).toBe('QUOTA_EXCEEDED');
        });

        it('is not retryable: trying again cannot help before the reset', () => {
            expect(parseUploadError(429, quota).retryable).toBe(false);
        });

        it('falls back to a generic message when the body has none', () => {
            const failure = parseUploadError(429, body({ error_code: 'QUOTA_EXCEEDED' }));
            expect(failure.message).toMatch(/limite/i);
            expect(failure.retryable).toBe(false);
        });
    });

    describe('quota service unavailable (503 QUOTA_UNAVAILABLE)', () => {
        it('shows the backend message and allows a retry', () => {
            const failure = parseUploadError(
                503,
                body({ error_code: 'QUOTA_UNAVAILABLE', message: 'Verifica della quota momentaneamente non disponibile. Riprova tra qualche minuto.' })
            );
            expect(failure.message).toBe('Verifica della quota momentaneamente non disponibile. Riprova tra qualche minuto.');
            expect(failure.code).toBe('QUOTA_UNAVAILABLE');
            expect(failure.retryable).toBe(true);
        });
    });

    describe('feature not available for the account (403 FEATURE_NOT_AVAILABLE)', () => {
        it('shows the backend message and offers no retry', () => {
            const failure = parseUploadError(
                403,
                body({ error_code: 'FEATURE_NOT_AVAILABLE', message: 'Questa funzione non è disponibile per il tuo account.' })
            );
            expect(failure.message).toBe('Questa funzione non è disponibile per il tuo account.');
            expect(failure.retryable).toBe(false);
        });
    });

    describe('App Check (403 APP_CHECK_FAILED)', () => {
        it('is a transient security check, not a permission problem: retryable', () => {
            const failure = parseUploadError(403, body({ error_code: 'APP_CHECK_FAILED', message: 'Invalid App Check token' }));
            expect(failure.message).toMatch(/verifica di sicurezza/i);
            expect(failure.message).not.toMatch(/permessi/i);
            expect(failure.message).toMatch(/incognito/i);
            expect(failure.retryable).toBe(true);
        });
    });

    describe('document scan (SYD-SEC-08)', () => {
        it('shows how to fix a PDF that could not be scanned', () => {
            const message = 'Non riusciamo a controllare questo PDF (per esempio contiene più di 5 immagini).';
            const failure = parseUploadError(422, body({ error_code: 'DOCUMENT_NOT_SCANNABLE', message }));
            expect(failure).toEqual({ message, code: 'DOCUMENT_NOT_SCANNABLE', retryable: false });
        });

        it.each(['DOCUMENT_REJECTED', 'DOCUMENT_NOT_SCANNABLE', 'DOCUMENT_TOO_LARGE'])(
            'shows the backend reason of %s, which says how to reach SYD',
            (code) => {
                const message = 'Questo documento non può essere usato. Per aiuto contatta SYD Bioedilizia: +39 000 · a@b.it.';
                const failure = parseUploadError(code === 'DOCUMENT_TOO_LARGE' ? 413 : 422, body({ error_code: code, message }));
                expect(failure).toEqual({ message, code, retryable: false });
            },
        );

        it.each([413, 415, 422])('a %i without a backend reason still says to contact SYD', (status) => {
            expect(parseUploadError(status, body({ detail: 'English' })).message).toContain(CONTACT_SYD);
        });

        it('offers a retry when the scan is unavailable', () => {
            const message = 'Il controllo dei documenti non è disponibile in questo momento. Riprova tra qualche minuto.';
            const failure = parseUploadError(503, body({ error_code: 'DOCUMENT_SCAN_UNAVAILABLE', message }));
            expect(failure).toEqual({ message, code: 'DOCUMENT_SCAN_UNAVAILABLE', retryable: true });
        });
    });

    it('shows the backend reason of a photo with too many pixels', () => {
        const message = 'La foto è troppo grande: supera i 50 megapixel.';
        const failure = parseUploadError(413, body({ error_code: 'IMAGE_TOO_LARGE', message }));
        expect(failure).toEqual({ message, code: 'IMAGE_TOO_LARGE', retryable: false });
    });

    it('maps 409 CHAT_FROZEN, 410 UPLOAD_SESSION_EXPIRED, and 502 FILE_METADATA_SAVE_FAILED', () => {
        const frozen = parseUploadError(
            409,
            body({ error_code: 'CHAT_FROZEN', message: 'Questa chat è in pausa.' })
        );
        expect(frozen).toEqual({ message: 'Questa chat è in pausa.', code: 'CHAT_FROZEN', retryable: false });
        expect(parseUploadError(409, '').retryable).toBe(false);

        const expired = parseUploadError(
            410,
            body({ error_code: 'UPLOAD_SESSION_EXPIRED', message: 'Sessione scaduta.' })
        );
        expect(expired).toEqual({ message: 'Sessione scaduta.', code: 'UPLOAD_SESSION_EXPIRED', retryable: true });
        expect(parseUploadError(410, '').retryable).toBe(true);

        const saveFail = parseUploadError(
            502,
            body({ error_code: 'FILE_METADATA_SAVE_FAILED', message: 'Salvataggio fallito.' })
        );
        expect(saveFail).toEqual({ message: 'Salvataggio fallito.', code: 'FILE_METADATA_SAVE_FAILED', retryable: true });
    });

    describe('other statuses', () => {
        it('429 without a quota code is a rate limit, retryable', () => {
            const failure = parseUploadError(429, body({ error: 'Rate limit exceeded: 20 per 1 minute' }));
            expect(failure.message).toBe('Troppe richieste. Riprova tra poco.');
            expect(failure.retryable).toBe(true);
        });

        it.each([
            [413, /troppo grande/i, false],
            [401, /sessione scaduta/i, false],
            [403, /permessi/i, false],
            [422, /non valido|non supportato/i, false],
            [503, /momentaneamente non disponibile/i, true],
            [500, /non riuscito/i, true],
            [502, /non riuscito/i, true],
        ])('maps %i to an Italian message', (status, message, retryable) => {
            const failure = parseUploadError(status, body({ detail: 'English backend text' }));
            expect(failure.message).toMatch(message);
            expect(failure.retryable).toBe(retryable);
        });

        it('never shows backend text that is not meant for users', () => {
            const failure = parseUploadError(
                500,
                body({ error_code: 'INTERNAL_SERVER_ERROR', message: 'An internal server error occurred.' })
            );
            expect(failure.message).not.toMatch(/internal server error/i);
        });

        it('ignores the body message of codes that are not quota codes', () => {
            const failure = parseUploadError(403, body({ error_code: 'PERMISSION_DENIED', message: 'Questa sessione appartiene a un altro utente.' }));
            expect(failure.message).toMatch(/permessi/i);
        });
    });

    describe('unreadable bodies', () => {
        it.each(['', 'not json', '<html>502 Bad Gateway</html>', 'null', '[]', '"text"'])(
            'handles %j without throwing',
            (text) => {
                expect(() => parseUploadError(500, text)).not.toThrow();
                expect(parseUploadError(500, text).retryable).toBe(true);
                expect(parseUploadError(429, text).retryable).toBe(true);
            }
        );

        it('does not trust a non-string message', () => {
            const failure = parseUploadError(429, body({ error_code: 'QUOTA_EXCEEDED', message: { evil: true } }));
            expect(typeof failure.message).toBe('string');
            expect(failure.message).toMatch(/limite/i);
        });
    });
});

describe('networkUploadFailure', () => {
    it('is retryable and tells the user to check the connection', () => {
        const failure = networkUploadFailure();
        expect(failure.retryable).toBe(true);
        expect(failure.message).toMatch(/connessione/i);
    });
});

describe('UploadError', () => {
    it('is an Error that carries the failure', () => {
        const failure = parseUploadError(413, '');
        const error = new UploadError(failure);
        expect(error).toBeInstanceOf(Error);
        expect(error.message).toBe(failure.message);
        expect(error.failure).toBe(failure);
        expect(error.name).toBe('UploadError');
    });
});
