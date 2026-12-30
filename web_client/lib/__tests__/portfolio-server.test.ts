import { PORTFOLIO_REVALIDATE_SECONDS, type PortfolioItem } from '@/lib/portfolio';
import { getPortfolio, resetServerPortfolioMemory } from '@/lib/portfolio/server';

// jsdom has a `window`, where getPortfolio() refuses to run: pretend to be the server.
jest.mock('@/lib/portfolio/runtime', () => ({ isBrowser: () => false }));

function makeProject(overrides: Partial<PortfolioItem> = {}): PortfolioItem {
    return {
        id: 'p1',
        title: 'Bagno',
        category: 'Bagno',
        location: 'Roma',
        image: null,
        description: '',
        stats: { area: '', duration: '', budget: '' },
        ...overrides,
    };
}

let errorSpy: jest.SpyInstance;
beforeEach(() => {
    errorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
    resetServerPortfolioMemory();
});
afterEach(() => errorSpy.mockRestore());

describe('getPortfolio (server)', () => {
    const originalFetch = global.fetch;
    afterEach(() => {
        global.fetch = originalFetch;
    });

    it('asks the backend directly, cached for the ISR interval', async () => {
        const projects = [makeProject()];
        global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => projects });

        await expect(getPortfolio()).resolves.toEqual(projects);
        expect(global.fetch).toHaveBeenCalledWith(
            expect.stringMatching(/\/api\/content\/portfolio$/),
            expect.objectContaining({ next: { revalidate: PORTFOLIO_REVALIDATE_SECONDS } }),
        );
    });

    it('sends X-SYD-Edge-Secret when EDGE_PROXY_SECRET is set and omits it when unset', async () => {
        const previous = process.env.EDGE_PROXY_SECRET;
        const projects = [makeProject()];
        try {
            process.env.EDGE_PROXY_SECRET = 'ssr-edge-secret';
            global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => projects });
            await getPortfolio();
            expect(global.fetch).toHaveBeenCalledWith(
                expect.stringMatching(/\/api\/content\/portfolio$/),
                expect.objectContaining({
                    headers: { 'X-SYD-Edge-Secret': 'ssr-edge-secret' },
                    next: { revalidate: PORTFOLIO_REVALIDATE_SECONDS },
                }),
            );

            delete process.env.EDGE_PROXY_SECRET;
            global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => projects });
            await getPortfolio();
            const [, init] = (global.fetch as jest.Mock).mock.calls[0];
            expect(init.headers).toBeUndefined();
        } finally {
            if (previous === undefined) delete process.env.EDGE_PROXY_SECRET;
            else process.env.EDGE_PROXY_SECRET = previous;
        }
    });

    it('never throws when the backend is down: no project, then the last real list', async () => {
        global.fetch = jest.fn().mockRejectedValue(new Error('timeout'));
        await expect(getPortfolio()).resolves.toEqual([]);

        const projects = [makeProject()];
        global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => projects });
        await getPortfolio();
        global.fetch = jest.fn().mockRejectedValue(new Error('timeout'));
        await expect(getPortfolio()).resolves.toEqual(projects);
    });
});
