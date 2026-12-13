import { render, screen } from '@testing-library/react';
import { HomeVariantRunner } from '../HomeVariantRunner';
import { reloadedReport, runVariantProbe } from '@/lib/diagnostics/home-variant-probe';
import { HOME_VARIANTS } from '@/lib/diagnostics/home-variants';

jest.mock('@/lib/diagnostics/home-variant-probe', () => ({
    clearStoredToken: jest.fn().mockResolvedValue(true),
    reloadedReport: jest.fn(() => ({ outcome: 'reloaded' })),
    runVariantProbe: jest.fn(() => Promise.resolve({ outcome: 'ok' })),
}));

const LAST = HOME_VARIANTS[HOME_VARIANTS.length - 1].id;
const KEY = 'syd-home-test';
const run = (extra: object = {}) =>
    sessionStorage.setItem(KEY, JSON.stringify({ id: 'ab12cd34', attempts: {}, results: {}, unsent: 0, ...extra }));

describe('HomeVariantRunner', () => {
    const fetchMock = jest.fn();

    beforeEach(() => {
        jest.clearAllMocks();
        sessionStorage.clear();
        fetchMock.mockResolvedValue({ ok: true });
        global.fetch = fetchMock as unknown as typeof fetch;
    });

    it('sends the last page and shows the code, still there after a reload', async () => {
        run();
        const { unmount } = render(<HomeVariantRunner variant={LAST} />);

        expect(await screen.findByText('ab12cd34')).toBeInTheDocument();
        expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toMatchObject({ kind: 'home_variant', runId: 'ab12cd34', variant: LAST, outcome: 'ok' });

        unmount();
        render(<HomeVariantRunner variant={LAST} />);
        expect(await screen.findByText('ab12cd34')).toBeInTheDocument();
        expect(runVariantProbe).toHaveBeenCalledTimes(1);
    });

    it('reports a page the browser keeps reloading instead of measuring it again', async () => {
        run({ attempts: { [LAST]: 2 } });
        render(<HomeVariantRunner variant={LAST} />);

        expect(await screen.findByText('ab12cd34')).toBeInTheDocument();
        expect(reloadedReport).toHaveBeenCalledTimes(1);
        expect(runVariantProbe).not.toHaveBeenCalled();
        expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toMatchObject({ outcome: 'reloaded', attempt: 3 });
    });

    it('links to the start page, and measures nothing, when no test is running', async () => {
        render(<HomeVariantRunner variant={LAST} />);

        expect(await screen.findByRole('link', { name: /inizio della prova/i })).toHaveAttribute('href', '/diagnostica/home');
        expect(runVariantProbe).not.toHaveBeenCalled();
        expect(fetchMock).not.toHaveBeenCalled();
    });

    it('asks for a screenshot when a report could not be sent', async () => {
        fetchMock.mockRejectedValue(new Error('offline'));
        run();
        render(<HomeVariantRunner variant={LAST} />);

        expect(await screen.findByText(/manda uno screenshot/i)).toBeInTheDocument();
    });
});
