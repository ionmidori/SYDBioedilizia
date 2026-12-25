import { mapErrorToMessage } from '../error-messages';

describe('mapErrorToMessage', () => {
    it.each([
        ['429 Too Many Requests', false],
        ['Quota exceeded for this project', false],
        ['Rate limit hit', false],
    ])('maps quota/rate-limit errors ("%s") to a non-retryable friendly message', (raw, retryable) => {
        const result = mapErrorToMessage(raw);
        expect(result).toEqual({
            message: 'Hai raggiunto il limite di richieste. Riprova tra qualche minuto.',
            retryable,
        });
    });

    it('shows the daily limit with its renewal time from the backend, not "tra qualche minuto"', () => {
        const message =
            'Hai raggiunto il limite giornaliero di messaggi in chat. Riprova domani dopo le 09:10. ' +
            'Con un account gratuito puoi scrivere fino a 300 messaggi al giorno.';
        const result = mapErrorToMessage(JSON.stringify({ error_code: 'QUOTA_EXCEEDED', message }));

        expect(result).toEqual({ message, retryable: false });
    });

    it('shows the quota store outage as a short wait, not as a used-up limit', () => {
        const message = 'Verifica della quota momentaneamente non disponibile. Riprova tra qualche minuto.';
        const result = mapErrorToMessage(JSON.stringify({ error_code: 'QUOTA_UNAVAILABLE', message }));

        expect(result).toEqual({ message, retryable: true });
    });

    it.each([
        ['401 Unauthorized', false],
        ['Auth token expired', false],
    ])('maps auth errors ("%s") to a non-retryable session-expired message', (raw, retryable) => {
        const result = mapErrorToMessage(raw);
        expect(result).toEqual({
            message: 'Sessione scaduta. Ricarica la pagina per continuare.',
            retryable,
        });
    });

    it.each(['503 Service Unavailable', '502 Bad Gateway'])(
        'maps upstream outage errors ("%s") to a retryable message',
        (raw) => {
            const result = mapErrorToMessage(raw);
            expect(result).toEqual({
                message: 'Il servizio è temporaneamente non disponibile. Riprova tra poco.',
                retryable: true,
            });
        }
    );

    it('falls back to the raw message with retryable=true for unrecognized errors', () => {
        expect(mapErrorToMessage('Something exploded')).toEqual({
            message: 'Something exploded',
            retryable: true,
        });
    });

    it('falls back to a generic message when the raw message is empty/undefined', () => {
        expect(mapErrorToMessage(undefined)).toEqual({
            message: 'Si è verificato un errore. Riprova.',
            retryable: true,
        });
        expect(mapErrorToMessage('')).toEqual({
            message: 'Si è verificato un errore. Riprova.',
            retryable: true,
        });
    });

    it('replaces the technical App Check refusal with Italian advice on private browsing', () => {
        const result = mapErrorToMessage(JSON.stringify({ error_code: 'APP_CHECK_FAILED', message: 'Missing App Check token' }));

        expect(result.message).toMatch(/verifica di sicurezza/i);
        expect(result.message).toMatch(/incognito/i);
        expect(result.message).toMatch(/blocchi dei contenuti/i);
        expect(result.message).not.toMatch(/App Check token/);
        expect(result.retryable).toBe(true);
    });

    it('shows the message of a JSON error body, never the raw JSON', () => {
        // The /api/chat proxy answers {error_code, message}; the AI SDK puts that
        // text in error.message.
        const raw = JSON.stringify({ error_code: 'BACKEND_ERROR', message: 'Errore del servizio.' });

        expect(mapErrorToMessage(raw)).toEqual({ message: 'Errore del servizio.', retryable: true });
    });

    it.each(['CHAT_MERGED', 'USER_CHAT_MISMATCH'])(
        'does not offer a retry for %s: the same chat id would be refused again',
        (code) => {
            const raw = JSON.stringify({ error_code: code, message: 'Ricarica la pagina per continuare.' });

            expect(mapErrorToMessage(raw)).toEqual({ message: 'Ricarica la pagina per continuare.', retryable: false });
        },
    );

    it('offers to open again a chat in pause, not to retry', () => {
        const result = mapErrorToMessage(JSON.stringify({ error_code: 'CHAT_FROZEN', message: 'x' }));

        expect(result).toMatchObject({ retryable: false, canReopen: true });
        expect(result.message).toContain('in pausa');
    });
});
