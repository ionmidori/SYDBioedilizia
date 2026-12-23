import { fetchValidated, fetchWithAuth } from '@/lib/api-client';
import { PasskeyListResponseSchema, type PasskeySummary } from '@/types/passkey';

const PASSKEYS_URL = '/api/py/passkey/credentials';

export const passkeysApi = {
    list: async (): Promise<PasskeySummary[]> =>
        (await fetchValidated(PASSKEYS_URL, PasskeyListResponseSchema)).passkeys,

    /** Resolves also when the passkey is already gone (removed from another device). */
    remove: async (id: string): Promise<void> => {
        const response = await fetchWithAuth(`${PASSKEYS_URL}/${encodeURIComponent(id)}`, { method: 'DELETE' });
        if (response.ok) return;
        const body = await response.json().catch(() => ({}));
        if (body?.error_code === 'PASSKEY_NOT_FOUND') return;
        throw body;
    },
};
