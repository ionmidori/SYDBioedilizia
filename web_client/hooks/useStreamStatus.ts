import { useEffect, useMemo, useState } from 'react';
import { useStatusQueue } from '@/hooks/useStatusQueue';

/** The status in force after `entries`: the last one, until a tool gives its result. */
function lastStatus(entries: readonly unknown[]): string | null {
    for (let i = entries.length - 1; i >= 0; i--) {
        const entry = entries[i];
        if (!entry || typeof entry !== 'object') continue;
        const { type, message } = entry as { type?: unknown; message?: unknown };
        if (type === 'tool_result') return null;
        if (type === 'status' && typeof message === 'string' && message) return message;
    }
    return null;
}

/**
 * The status the backend sent for the turn in progress (ADK stream data).
 *
 * The queue shows each status for a moment even when several arrive together;
 * the last one then stays while it is in force. `data` grows for the whole
 * session, so the entries of earlier turns are skipped: the last status of a
 * turn must not show again when the next one starts.
 */
export function useStreamStatus(
    data: readonly unknown[] | undefined,
    isLoading: boolean,
): { currentStatus: string | null; clearStatus: () => void } {
    const { currentStatus: queuedStatus, addStatus, clearQueue } = useStatusQueue();
    const length = data?.length ?? 0;

    // Where the turn starts in `data`: follows its end while no turn runs, and
    // when it shrinks (new session). State adjusted during render.
    const [turnStart, setTurnStart] = useState(length);
    if (turnStart > length || (!isLoading && turnStart !== length)) setTurnStart(length);

    const turnStatus = useMemo(
        () => (isLoading ? lastStatus((data ?? []).slice(turnStart)) : null),
        [data, isLoading, turnStart],
    );

    useEffect(() => {
        if (turnStatus) addStatus(turnStatus);
    }, [turnStatus, addStatus]);

    return { currentStatus: queuedStatus ?? turnStatus, clearStatus: clearQueue };
}
