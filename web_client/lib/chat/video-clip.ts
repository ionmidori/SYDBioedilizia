import type { VideoRange } from '@/types/media';

/** Seconds of one video SYD watches. Golden Sync: MAX_VIDEO_SECONDS in
 *  backend_python/src/core/media_policy.py, which enforces it. */
export const MAX_VIDEO_SECONDS = 60;

/** Start and end of the selection, in seconds. */
export type Selection = [number, number];

export function firstSelection(duration: number): Selection {
    return [0, Math.min(duration, MAX_VIDEO_SECONDS)];
}

/** The selection after a handle moved: past the limit, the other handle follows. */
export function moveSelection(previous: Selection, next: Selection): Selection {
    const [start, end] = next;
    if (end - start <= MAX_VIDEO_SECONDS) return next;
    return start === previous[0] ? [end - MAX_VIDEO_SECONDS, end] : [start, start + MAX_VIDEO_SECONDS];
}

/** Whether the browser could read how long the video is (some files say Infinity). */
export function isKnownDuration(duration: number): boolean {
    return Number.isFinite(duration) && duration > 0;
}

/** The part to send, or undefined when there is none: the backend then takes the first seconds. */
export function selectedRange([start, end]: Selection, duration: number): VideoRange | undefined {
    if (!isKnownDuration(duration) || end <= start) return undefined;
    return { startSeconds: start, endSeconds: end };
}
