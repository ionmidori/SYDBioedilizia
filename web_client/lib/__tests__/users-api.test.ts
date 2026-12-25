import { usersApi } from '../users-api';

// Only the network is replaced: the real `fetchValidated` runs, so these tests see the schema.
const mockFetch = jest.fn();

function res(body: unknown, ok = true) {
    return { ok, status: ok ? 200 : 500, json: () => Promise.resolve(body) } as unknown as Response;
}

const realFetch = global.fetch;

beforeEach(() => {
    mockFetch.mockReset();
    global.fetch = mockFetch;
    jest.spyOn(console, 'error').mockImplementation(() => undefined);
});

afterEach(() => {
    global.fetch = realFetch;
    jest.restoreAllMocks();
});

describe('usersApi.getPreferences', () => {
    it('returns the preferences payload', async () => {
        const prefs = {
            notifications: { email: true, quoteReady: false },
            ui: { theme: 'light', sidebarCollapsed: true },
        };
        mockFetch.mockResolvedValue(res(prefs));
        await expect(usersApi.getPreferences()).resolves.toEqual(prefs);
        expect(mockFetch).toHaveBeenCalledWith(
            expect.stringContaining('/users/preferences'),
            expect.anything()
        );
    });

    it('accepts the backend defaults, where no theme is sent as null', async () => {
        const defaults = {
            notifications: { email: true, quoteReady: true },
            ui: { theme: null, sidebarCollapsed: false },
        };
        mockFetch.mockResolvedValue(res(defaults));
        await expect(usersApi.getPreferences()).resolves.toEqual(defaults);
    });

    it('rejects a payload of the wrong shape', async () => {
        mockFetch.mockResolvedValue(res({ notifications: { email: 'yes' } }));
        await expect(usersApi.getPreferences()).rejects.toThrow(
            'Impossibile caricare le preferenze'
        );
    });

    it('throws the Italian message on failure', async () => {
        mockFetch.mockResolvedValue(res({}, false));
        await expect(usersApi.getPreferences()).rejects.toThrow(
            'Impossibile caricare le preferenze'
        );
    });
});

describe('usersApi.updatePreferences', () => {
    it('PATCHes the partial update', async () => {
        mockFetch.mockResolvedValue(res({}));
        await expect(
            usersApi.updatePreferences({ ui: { sidebarCollapsed: true } })
        ).resolves.toBeUndefined();
        expect(mockFetch).toHaveBeenCalledWith(
            expect.stringContaining('/users/preferences'),
            expect.objectContaining({
                method: 'PATCH',
                body: JSON.stringify({ ui: { sidebarCollapsed: true } }),
            })
        );
    });

    it('throws the Italian message on failure', async () => {
        mockFetch.mockResolvedValue(res({}, false));
        await expect(usersApi.updatePreferences({})).rejects.toThrow(
            'Impossibile aggiornare le preferenze'
        );
    });
});
