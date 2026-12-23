import { renderHook } from '@testing-library/react';
import {
  DEFAULT_TEXTAREA_MAX_HEIGHT,
  useAutoResizeTextarea,
} from '../useAutoResizeTextarea';

function makeTextarea(getScrollHeight: () => number): HTMLTextAreaElement {
  const el = document.createElement('textarea');
  Object.defineProperty(el, 'scrollHeight', {
    configurable: true,
    get: getScrollHeight,
  });
  return el;
}

describe('useAutoResizeTextarea', () => {
  it('sets height to scrollHeight and hides overflow when content fits within maxHeight', () => {
    const el = makeTextarea(() => 72);
    const ref = { current: el };

    renderHook(({ value }) => useAutoResizeTextarea(ref, value), {
      initialProps: { value: 'Riga 1\nRiga 2' },
    });

    expect(el.style.height).toBe('72px');
    expect(el.style.overflowY).toBe('hidden');
  });

  it('clamps height to maxHeight and enables vertical scroll when content overflows', () => {
    const el = makeTextarea(() => 260);
    const ref = { current: el };

    renderHook(({ value }) => useAutoResizeTextarea(ref, value), {
      initialProps: { value: 'Testo lungo\n'.repeat(12) },
    });

    expect(DEFAULT_TEXTAREA_MAX_HEIGHT).toBe(144);
    expect(el.style.height).toBe(`${DEFAULT_TEXTAREA_MAX_HEIGHT}px`);
    expect(el.style.overflowY).toBe('auto');
  });

  it('respects a custom maxHeight', () => {
    const el = makeTextarea(() => 200);
    const ref = { current: el };

    renderHook(() => useAutoResizeTextarea(ref, 'x', 100));

    expect(el.style.height).toBe('100px');
    expect(el.style.overflowY).toBe('auto');
  });

  it('collapses back when the value is cleared (programmatic reset after submit)', () => {
    let currentScrollHeight = 96;
    const el = makeTextarea(() => currentScrollHeight);
    const ref = { current: el };

    const { rerender } = renderHook(({ value }) => useAutoResizeTextarea(ref, value), {
      initialProps: { value: 'Riga 1\nRiga 2\nRiga 3' },
    });
    expect(el.style.height).toBe('96px');

    currentScrollHeight = 36;
    rerender({ value: '' });
    expect(el.style.height).toBe('36px');
    expect(el.style.overflowY).toBe('hidden');
  });

  it('re-measures height when layoutKey changes even if value is unchanged', () => {
    let currentScrollHeight = 40;
    const el = makeTextarea(() => currentScrollHeight);
    const ref = { current: el };

    const { rerender } = renderHook(
      ({ value, layoutKey }) =>
        useAutoResizeTextarea(ref, value, DEFAULT_TEXTAREA_MAX_HEIGHT, layoutKey),
      {
        initialProps: { value: 'Testo lungo su una riga larga', layoutKey: 'voice:true' },
      },
    );
    expect(el.style.height).toBe('40px');

    currentScrollHeight = 64;
    rerender({ value: 'Testo lungo su una riga larga', layoutKey: 'voice:false' });
    expect(el.style.height).toBe('64px');
  });

  it('does nothing when the ref is empty', () => {
    const ref = { current: null };
    expect(() => renderHook(() => useAutoResizeTextarea(ref, 'x'))).not.toThrow();
  });

  describe('ResizeObserver width synchronization', () => {
    let observerCallback: ResizeObserverCallback | null = null;
    let observeMock: jest.Mock;
    let disconnectMock: jest.Mock;
    let originalResizeObserver: typeof ResizeObserver | undefined;

    beforeEach(() => {
      observerCallback = null;
      observeMock = jest.fn();
      disconnectMock = jest.fn();
      originalResizeObserver = globalThis.ResizeObserver;

      globalThis.ResizeObserver = jest.fn((cb: ResizeObserverCallback) => {
        observerCallback = cb;
        return {
          observe: observeMock,
          unobserve: jest.fn(),
          disconnect: disconnectMock,
        };
      }) as unknown as typeof ResizeObserver;
    });

    afterEach(() => {
      if (originalResizeObserver === undefined) {
        delete (globalThis as { ResizeObserver?: typeof ResizeObserver }).ResizeObserver;
      } else {
        globalThis.ResizeObserver = originalResizeObserver;
      }
    });

    it('re-measures height when the textarea width changes without a value or layoutKey change', () => {
      let currentWidth = 40;
      let currentScrollHeight = 144;
      const el = makeTextarea(() => currentScrollHeight);
      Object.defineProperty(el, 'clientWidth', {
        configurable: true,
        get: () => currentWidth,
      });
      const ref = { current: el };

      const { unmount } = renderHook(({ value }) => useAutoResizeTextarea(ref, value), {
        initialProps: { value: 'Ciao vorrei ristrutturare il bagno' },
      });

      expect(observeMock).toHaveBeenCalledWith(el);
      expect(el.style.height).toBe('144px');
      expect(el.style.overflowY).toBe('hidden');

      // Width widens back to normal composer width; height must shrink to fit 1 line.
      currentWidth = 240;
      currentScrollHeight = 24;
      observerCallback?.([], {} as ResizeObserver);

      expect(el.style.height).toBe('24px');
      expect(el.style.overflowY).toBe('hidden');

      unmount();
      expect(disconnectMock).toHaveBeenCalledTimes(1);
    });

    it('ignores height-only ResizeObserver notifications when clientWidth is unchanged', () => {
      let currentScrollHeight = 48;
      const el = makeTextarea(() => currentScrollHeight);
      Object.defineProperty(el, 'clientWidth', {
        configurable: true,
        get: () => 240,
      });
      const ref = { current: el };

      renderHook(({ value }) => useAutoResizeTextarea(ref, value), {
        initialProps: { value: 'Due righe\ndi testo' },
      });
      expect(el.style.height).toBe('48px');

      // Simulate height-only observer tick without width change: must not re-measure.
      currentScrollHeight = 96;
      observerCallback?.([], {} as ResizeObserver);

      expect(el.style.height).toBe('48px');
    });
  });
});
