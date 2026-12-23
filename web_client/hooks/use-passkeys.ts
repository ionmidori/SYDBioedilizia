import { useCallback } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuth } from '@/hooks/useAuth';
import { passkeysApi } from '@/lib/passkeys-api';

const PASSKEYS_QUERY_KEY = ['passkeys'] as const;

/** The passkeys of the signed-in user. */
export function usePasskeys() {
    const { user } = useAuth();
    return useQuery({
        queryKey: [...PASSKEYS_QUERY_KEY, user?.uid],
        queryFn: passkeysApi.list,
        enabled: !!user,
        // The date of last use changes at a sign-in on any device.
        staleTime: 0,
    });
}

/** Reads the list again (after an activation). */
export function useRefreshPasskeys() {
    const queryClient = useQueryClient();
    return useCallback(() => queryClient.invalidateQueries({ queryKey: PASSKEYS_QUERY_KEY }), [queryClient]);
}

/**
 * Removes a passkey. The marker of this device (`lib/auth/passkey-device`) stays: nobody knows
 * whether the passkey was the one of this device. When it was, the next biometric sign-in is
 * refused and `usePasskey` clears the marker then.
 */
export function useRemovePasskey() {
    const refresh = useRefreshPasskeys();
    // Returned: pending until the list is read again, so a removed passkey is never offered.
    return useMutation({ mutationFn: passkeysApi.remove, onSuccess: () => refresh() });
}
