'use client';

import { useCallback, useEffect, useState } from 'react';

const spaceBelow = (element: HTMLElement) =>
  Math.max(0, Math.round(window.innerHeight - element.getBoundingClientRect().top));

/**
 * The space, in px, from the top of an element to the bottom of the screen (0 without the
 * element). Measured again when the element changes size and when the screen does (the mobile
 * keyboard opens): the chat composer's space, so a sheet at half height rests above it.
 * A callback ref, not a ref object: the element may appear later (the chat opens) and go away.
 * A move does not resize it (the chat window slides in): the returned `measure` is for the end of
 * such an animation.
 */
export function useSpaceBelow<T extends HTMLElement>(): [(element: T | null) => void, number, () => void] {
  const [element, setElement] = useState<T | null>(null);
  const [space, setSpace] = useState(0);

  const ref = useCallback((node: T | null) => {
    setElement(node);
    if (node) setSpace(spaceBelow(node));
  }, []);
  const measure = useCallback(() => {
    if (element) setSpace(spaceBelow(element));
  }, [element]);

  useEffect(() => {
    if (!element) return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    window.addEventListener('resize', measure);
    window.visualViewport?.addEventListener('resize', measure);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', measure);
      window.visualViewport?.removeEventListener('resize', measure);
    };
  }, [element, measure]);

  return [ref, element ? space : 0, measure];
}
