import { render, screen, waitFor } from '@testing-library/react';
import { AppCheckProbe } from '../AppCheckProbe';
import { runAppCheckProbe } from '@/lib/diagnostics/app-check-probe';

jest.mock('@/lib/firebase', () => ({ appCheck: undefined }));
jest.mock('@/lib/diagnostics/app-check-probe', () => ({
    newReportId: () => 'ab12cd34',
    runAppCheckProbe: jest.fn(),
}));

const mockProbe = runAppCheckProbe as jest.Mock;

const REPORT = {
    userAgent: 'ua',
    language: 'it',
    cookieEnabled: true,
    appCheckEnabled: true,
    siteKeySet: true,
    steps: [],
    cspViolations: [],
    resources: [],
    recaptchaIframes: [],
    visibility: [],
    totalMs: 1000,
};

describe('AppCheckProbe', () => {
    const originalFetch = global.fetch;
    let fetchMock: jest.Mock;

    beforeEach(() => {
        fetchMock = jest.fn().mockResolvedValue({ ok: true });
        global.fetch = fetchMock as unknown as typeof fetch;
        mockProbe.mockImplementation(async ({ onStep }) => {
            onStep({ name: 'script', outcome: 'ok', ms: 300 });
            onStep({ name: 'ready', outcome: 'timeout', ms: 20000 });
            return REPORT;
        });
    });

    afterEach(() => {
        global.fetch = originalFetch;
    });

    it('shows each step and sends the report once, with its code', async () => {
        render(<AppCheckProbe />);

        expect(await screen.findByText('Prova completata, puoi chiudere la pagina.')).toBeInTheDocument();
        expect(screen.getByText('Caricamento della verifica')).toBeInTheDocument();
        expect(screen.getByText('nessuna risposta')).toBeInTheDocument();
        expect(screen.getByText('ab12cd34')).toBeInTheDocument();
        expect(fetchMock).toHaveBeenCalledTimes(1);
        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe('/api/diagnostics/app-check');
        expect(JSON.parse(init.body)).toEqual({ reportId: 'ab12cd34', ...REPORT });
    });

    it('asks for a screenshot when the report cannot be sent', async () => {
        fetchMock.mockResolvedValue({ ok: false });

        render(<AppCheckProbe />);

        await waitFor(() => expect(screen.getByText(/l'invio non è riuscito/)).toBeInTheDocument());
    });
});
