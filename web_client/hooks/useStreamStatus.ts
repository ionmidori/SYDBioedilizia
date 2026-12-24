import { useEffect, useRef } from 'react';
import { useStatusQueue } from '@/hooks/useStatusQueue';

/**
 * The status the backend sent for the turn in progress (ADK stream data).
 *
 * A status stays while it is the latest entry of `data`. `data` grows for the
 * whole session, so the entries of earlier turns are skipped: the last status of
 * a turn must not show again when the next one starts.
 */
export function useStreamStatus(
    data: readonly unknown[] | undefined,
    isLoading: boolean,
): { currentStatus: string | null; clearStatus: () => void } {
    const { currentStatus, addStatus, clearQueue } = useStatusQueue();
    const earlierTurnsRef = useRef(0);

    useEffect(() => {
        const length = data?.length ?? 0;
        if (!isLoading) {
            earlierTurnsRef.current = length;
            return;
        }
        if (!data || length <= earlierTurnsRef.current) return;

        const latest = data[length - 1];
        if (!latest || typeof latest !== 'object') return;
        const { type, message } = latest as { type?: unknown; message?: unknown };
        if (type === 'status' && typeof message === 'string' && message) addStatus(message);
    }, [data, isLoading, addStatus]);

    return { currentStatus, clearStatus: clearQueue };
}
