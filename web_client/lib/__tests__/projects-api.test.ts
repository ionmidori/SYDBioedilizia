import { fetchWithAuth } from '@/lib/api-client';
import { projectsApi } from '../projects-api';

jest.mock('@/lib/api-client', () => ({
    fetchWithAuth: jest.fn(),
    describeApiError: jest.requireActual('@/lib/api-client').describeApiError,
}));

const mockFetchWithAuth = fetchWithAuth as jest.Mock;

function res(body: unknown, init: { ok?: boolean; status?: number; jsonFails?: boolean } = {}) {
    return {
        ok: init.ok ?? true,
        status: init.status ?? (init.ok === false ? 500 : 200),
        json: init.jsonFails
            ? () => Promise.reject(new SyntaxError('not json'))
            : () => Promise.resolve(body),
    } as unknown as Response;
}

beforeEach(() => {
    mockFetchWithAuth.mockReset();
});

describe('projectsApi.getProject', () => {
    const project = {
        session_id: 's1',
        user_id: 'u1',
        title: 'Casa',
        status: 'draft',
        created_at: '2026-12-01T10:00:00Z',
        updated_at: '2026-12-01T10:00:00Z',
    };

    it('returns the validated project', async () => {
        mockFetchWithAuth.mockResolvedValue(res(project));
        await expect(projectsApi.getProject('s1')).resolves.toMatchObject({ session_id: 's1', title: 'Casa' });
        expect(mockFetchWithAuth).toHaveBeenCalledWith(expect.stringContaining('/projects/s1'));
    });

    // The body FastAPI really sends: the status is only on the response, never in the JSON.
    it('maps a 404 to null instead of throwing', async () => {
        mockFetchWithAuth.mockResolvedValue(
            res({ detail: 'PROGETTO_NON_TROVATO_BACKEND' }, { ok: false, status: 404 })
        );
        await expect(projectsApi.getProject('missing')).resolves.toBeNull();
    });

    it('keeps the backend message of other errors', async () => {
        mockFetchWithAuth.mockResolvedValue(res({ message: 'boom' }, { ok: false, status: 500 }));
        await expect(projectsApi.getProject('s1')).rejects.toThrow('boom');
    });

    it('never shows the raw App Check rejection to the user', async () => {
        mockFetchWithAuth.mockResolvedValue(
            res({ error_code: 'APP_CHECK_FAILED', message: 'Missing App Check token' }, { ok: false, status: 403 })
        );
        await expect(projectsApi.getProject('s1')).rejects.toThrow(/verifica di sicurezza/i);
    });

    it('falls back to a generic message when the error is not JSON', async () => {
        mockFetchWithAuth.mockResolvedValue(res(null, { ok: false, status: 502, jsonFails: true }));
        await expect(projectsApi.getProject('s1')).rejects.toThrow('Errore di caricamento. Riprova.');
    });

    it('rejects a project of the wrong shape with a readable message', async () => {
        const errorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
        mockFetchWithAuth.mockResolvedValue(res({ session_id: 42 }));
        await expect(projectsApi.getProject('s1')).rejects.toThrow('Errore nel recupero del progetto');
        errorSpy.mockRestore();
    });
});

describe('projectsApi — no project to list, create, rename or delete (Phase 139)', () => {
    it('has no such calls: the user has one chat, chosen by the backend', () => {
        expect(projectsApi).not.toHaveProperty('createProject');
        expect(projectsApi).not.toHaveProperty('updateProject');
        expect(projectsApi).not.toHaveProperty('deleteProject');
        expect(projectsApi).not.toHaveProperty('listProjects');
    });
});

describe('projectsApi.addProjectFile', () => {
    const metadata = { file_id: 'f1', url: 'https://x/f.png', name: 'f.png', type: 'image', size: 1 };

    it('POSTs the file metadata', async () => {
        mockFetchWithAuth.mockResolvedValue(res({}));
        await expect(projectsApi.addProjectFile('s1', metadata)).resolves.toBeUndefined();
        expect(mockFetchWithAuth).toHaveBeenCalledWith(
            expect.stringContaining('/projects/s1/files'),
            expect.objectContaining({ method: 'POST', body: JSON.stringify(metadata) })
        );
    });

    it('throws on failure', async () => {
        mockFetchWithAuth.mockResolvedValue(res({}, { ok: false }));
        await expect(projectsApi.addProjectFile('s1', metadata)).rejects.toThrow(
            'Impossibile salvare i metadati del file'
        );
    });
});

describe('projectsApi.updateProjectDetails', () => {
    const details = {
        id: 's1', footage_sqm: 80, property_type: 'apartment' as const,
        address: { street: 'Via Roma 1', city: 'Roma', zip: '00100' },
        budget_cap: 30000, renovation_constraints: [],
    };

    it('PATCHes the details through fetchWithAuth (carries App Check)', async () => {
        mockFetchWithAuth.mockResolvedValue(res({ success: true }));
        await projectsApi.updateProjectDetails('s1', details);
        expect(mockFetchWithAuth).toHaveBeenCalledWith(
            expect.stringMatching(/\/projects\/s1\/details$/),
            expect.objectContaining({ method: 'PATCH', body: JSON.stringify(details) })
        );
    });

    it('throws the backend message on failure', async () => {
        mockFetchWithAuth.mockResolvedValue(res({ message: 'Progetto non trovato' }, { ok: false }));
        await expect(projectsApi.updateProjectDetails('s1', details)).rejects.toThrow('Progetto non trovato');
    });
});
