/**
 * The videos of a selection, whose part to keep is asked one at a time
 * (`VideoTrimmer`), shared by the chat composer and the dashboard uploader.
 */
import { useState } from 'react';
import type { VideoRange } from '@/types/media';

interface TrimSession {
    /** The first one is on screen. */
    queue: readonly File[];
    /** Files handed back after the last video: those given with them, then the confirmed videos. */
    ready: File[];
    clips: ReadonlyMap<File, VideoRange>;
}

/** `onDone` gets the files to attach and the part chosen of each video; a cancelled video is left out. */
export function useVideoTrimQueue(onDone: (files: File[], clips: ReadonlyMap<File, VideoRange>) => void) {
    const [session, setSession] = useState<TrimSession | null>(null);

    /** To the next video, or hand everything back after the last one. */
    const advance = (current: TrimSession) => {
        const queue = current.queue.slice(1);
        if (queue.length > 0) {
            setSession({ ...current, queue });
            return;
        }
        setSession(null);
        if (current.ready.length > 0) onDone(current.ready, current.clips);
    };

    const trimVideos = (videos: File[], ready: File[] = []) => {
        setSession({ queue: videos, ready, clips: new Map() });
    };

    return {
        trimVideos,
        /** Set as the `key` of the dialog: each video starts from a clean one. */
        trimmerKey: session?.queue.length ?? 0,
        trimmerProps: {
            file: session?.queue[0] ?? null,
            isOpen: session !== null,
            onConfirm: (file: File, range?: VideoRange) => {
                if (!session) return;
                const clips = range ? new Map(session.clips).set(file, range) : session.clips;
                advance({ ...session, ready: [...session.ready, file], clips });
            },
            onCancel: () => {
                if (session) advance(session);
            },
        },
    };
}
