import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PasskeyManager } from '../PasskeyManager';
import { clearDevicePasskey, hasDevicePasskey, markDevicePasskey } from '@/lib/auth/passkey-device';

const mockFetchWithAuth = jest.fn();
jest.mock('@/lib/api-client', () => {
    const actual = jest.requireActual('@/lib/api-client');
    return {
        ...actual,
        fetchWithAuth: (...a: unknown[]) => mockFetchWithAuth(...a),
        fetchValidated: async (url: string, schema: { parse: (v: unknown) => unknown }) => {
            const res = await mockFetchWithAuth(url);
            const body = await res.json();
            if (!res.ok) throw body;
            return schema.parse(body);
        },
    };
});

let mockUser: { uid: string; email: string | null; isAnonymous: boolean };
jest.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: mockUser }) }));

jest.mock('@/components/auth/PasskeyButton', () => ({
    PasskeyButton: ({ onSuccess }: { onSuccess?: () => void }) => <button onClick={onSuccess}>Attiva</button>,
}));

const IPHONE = { id: 'cred-1', device_name: 'iPhone', created_at: '2026-06-01T10:00:00Z', last_used_at: '2026-12-20T10:00:00Z' };
const OLD = { id: 'cred-2', device_name: null, created_at: '2026-01-05T10:00:00Z', last_used_at: null };

const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
const refused = (status: number, body: unknown) => ({ ok: false, status, json: async () => body });

/** The backend: a list, and the answer to a removal. */
function backend(passkeys: unknown[], removal: unknown = { ok: true, status: 204 }) {
    let current = passkeys;
    mockFetchWithAuth.mockImplementation(async (url: string, options?: { method?: string }) => {
        if (options?.method !== 'DELETE') return ok({ passkeys: current });
        const answer = removal as { ok: boolean };
        if (answer.ok) current = current.filter((p) => !url.endsWith((p as { id: string }).id));
        return answer;
    });
}

const onChange = jest.fn();
function renderManager() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <PasskeyManager onChange={onChange} />
        </QueryClientProvider>,
    );
}

async function askRemoval(name: string) {
    fireEvent.click(await screen.findByRole('button', { name }));
    return screen.findByRole('dialog');
}

const deletions = () => mockFetchWithAuth.mock.calls.filter(([, o]) => o?.method === 'DELETE');

describe('PasskeyManager', () => {
    beforeEach(() => {
        jest.clearAllMocks();
        mockUser = { uid: 'u1', email: 'mario@example.com', isAnonymous: false };
        clearDevicePasskey();
    });

    it('lists each passkey with its device, activation and last use', async () => {
        backend([IPHONE, OLD]);
        renderManager();
        expect(screen.getByText('Caricamento delle passkey…')).toBeInTheDocument();

        const [first, second] = await screen.findAllByRole('listitem');
        expect(first).toHaveTextContent('iPhone');
        expect(first).toHaveTextContent('Attivata il 01 giu 2026');
        expect(first).toHaveTextContent('Ultimo uso: 20 dic 2026');
        expect(second).toHaveTextContent('Dispositivo non indicato');
        expect(second).toHaveTextContent('Ultimo uso: non disponibile');
    });

    it('says when there is none', async () => {
        backend([]);
        renderManager();
        expect(await screen.findByText('Nessuna passkey attiva su questo account.')).toBeInTheDocument();
    });

    it('shows a loading error and reads the list again on request', async () => {
        mockFetchWithAuth.mockResolvedValueOnce(refused(500, {}));
        renderManager();
        expect(await screen.findByRole('alert')).toHaveTextContent('Impossibile caricare le passkey.');

        backend([IPHONE]);
        fireEvent.click(screen.getByRole('button', { name: 'Riprova' }));
        expect(await screen.findByText('iPhone')).toBeInTheDocument();
    });

    it('asks to confirm, says the passkey stays in the keychain, and does nothing on cancel', async () => {
        backend([IPHONE]);
        renderManager();
        const dialog = await askRemoval('Rimuovi la passkey iPhone');
        expect(dialog).toHaveTextContent('Questa passkey non potrà più accedere al tuo account SYD.');
        expect(dialog).toHaveTextContent('toglila anche dalle impostazioni delle password');

        fireEvent.click(within(dialog).getByRole('button', { name: 'Annulla' }));
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        expect(deletions()).toHaveLength(0);
    });

    it('removes the passkey, updates the list and points to the open sessions', async () => {
        backend([IPHONE, OLD]);
        renderManager();
        const dialog = await askRemoval('Rimuovi la passkey iPhone');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Rimuovi' }));

        expect(await screen.findByRole('status')).toHaveTextContent('Passkey rimossa.');
        expect(screen.getByRole('link', { name: /Disconnetti anche tutti i dispositivi/ })).toHaveAttribute('href', '#sessioni');
        expect(deletions()[0][0]).toBe('/api/py/passkey/credentials/cred-1');
        expect(screen.getAllByRole('listitem')).toHaveLength(1);
        expect(onChange).toHaveBeenCalled();
    });

    it('keeps the device marker: the removed passkey may be of another device', async () => {
        markDevicePasskey();
        backend([IPHONE]);
        renderManager();
        const dialog = await askRemoval('Rimuovi la passkey iPhone');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Rimuovi' }));
        await screen.findByRole('status');
        expect(hasDevicePasskey()).toBe(true);
    });

    it('asks to sign in again when the sign-in is old, and keeps the passkey', async () => {
        backend([IPHONE], refused(403, { error_code: 'RECENT_LOGIN_REQUIRED' }));
        renderManager();
        const dialog = await askRemoval('Rimuovi la passkey iPhone');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Rimuovi' }));
        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Per sicurezza serve un accesso recente. Esci e accedi di nuovo.',
        );
        expect(onChange).not.toHaveBeenCalled();
    });

    it('shows a generic error when the removal fails', async () => {
        backend([IPHONE], refused(500, { message: 'Internal' }));
        renderManager();
        const dialog = await askRemoval('Rimuovi la passkey iPhone');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Rimuovi' }));
        expect(await within(dialog).findByRole('alert')).toHaveTextContent('Impossibile rimuovere la passkey. Riprova.');
    });

    it('takes a passkey already removed elsewhere as removed', async () => {
        backend([IPHONE], refused(404, { error_code: 'PASSKEY_NOT_FOUND' }));
        renderManager();
        const dialog = await askRemoval('Rimuovi la passkey iPhone');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Rimuovi' }));
        expect(await screen.findByRole('status')).toHaveTextContent('Passkey rimossa.');
    });

    it('reads the list again after an activation', async () => {
        backend([]);
        renderManager();
        await screen.findByText('Nessuna passkey attiva su questo account.');
        backend([IPHONE]);
        fireEvent.click(screen.getByRole('button', { name: 'Attiva' }));
        expect(await screen.findByText('iPhone')).toBeInTheDocument();
        expect(onChange).toHaveBeenCalled();
    });
});
