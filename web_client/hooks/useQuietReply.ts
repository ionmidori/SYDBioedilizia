import { useEffect, useState } from 'react';

// The backend sends its "still working" status after 3 s of silence: a little
// later, so that the indicator comes back with that status already in it.
const QUIET_AFTER_MS = 3500;

/**
 * True when a reply being written has had no new text for a few seconds: a slow
 * model or a tool after the first sentence. `progress` identifies the text shown
 * so far (it changes with every new piece); null when no reply is being written.
 */
export function useQuietReply(progress: string | null): boolean {
    const [quietAt, setQuietAt] = useState<string | null>(null);

    useEffect(() => {
        if (progress === null) return;
        const timer = setTimeout(() => setQuietAt(progress), QUIET_AFTER_MS);
        return () => clearTimeout(timer);
    }, [progress]);

    return progress !== null && quietAt === progress;
}
