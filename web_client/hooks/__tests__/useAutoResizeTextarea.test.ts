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
});
