'use client';

import { useLayoutEffect, useState } from 'react';

/**
 * The space, in px, from the top of an element to the bottom of the screen (0 without the
 * element). Measured again when the element changes size and when the screen does (the mobile
 * keyboard opens): the chat composer's space, so a sheet at half height rests above it.
 * A callback ref, not a ref object: the element may appear later (the chat opens) and go away.
 */
export function useSpaceBelow<T extends HTMLElement>(): [(element: T | null) => void, number] {
  const [element, setElement] = useState<T | null>(null);
  const [space, setSpace] = useState(0);

  useLayoutEffect(() => {
    if (!element) return;
    const measure = () => setSpace(Math.max(0, Math.round(window.innerHeight - element.getBoundingClientRect().top)));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    window.addEventListener('resize', measure);
    window.visualViewport?.addEventListener('resize', measure);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', measure);
      window.visualViewport?.removeEventListener('resize', measure);
    };
  }, [element]);

  return [setElement, element ? space : 0];
}
