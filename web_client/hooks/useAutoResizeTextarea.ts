'use client';

import { useLayoutEffect, type RefObject } from 'react';

/** ~5-6 lines of 16px text: past this the textarea scrolls instead of growing. */
export const DEFAULT_TEXTAREA_MAX_HEIGHT = 144;

/**
 * Grows a `<textarea>` with its content, up to `maxHeight`, then lets it scroll.
 *
 * Runs on every `value` change, including programmatic ones (dictated text appended,
 * input cleared after send), so the height never goes stale. Layout effect: the new
 * height is applied before paint, so the composer does not flash at the old size.
 */
export function useAutoResizeTextarea(
  textareaRef: RefObject<HTMLTextAreaElement | null>,
  value: string,
  maxHeight: number = DEFAULT_TEXTAREA_MAX_HEIGHT,
  layoutKey?: unknown,
): void {
  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;

    // Reset first: scrollHeight never shrinks below the current explicit height.
    el.style.height = 'auto';
    const contentHeight = el.scrollHeight;
    const nextHeight = Math.min(contentHeight, maxHeight);
    el.style.height = `${nextHeight}px`;
    el.style.overflowY = contentHeight > maxHeight ? 'auto' : 'hidden';
  }, [textareaRef, value, maxHeight, layoutKey]);
}
