import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { useSpaceBelow } from '../use-space-below';

let observed: ResizeObserverCallback | null = null;
beforeAll(() => {
  global.ResizeObserver = class {
    constructor(callback: ResizeObserverCallback) {
      observed = callback;
    }
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

function Probe({ top, shown = true }: { top: number; shown?: boolean }) {
  const [ref, space, measure] = useSpaceBelow<HTMLDivElement>();
  return (
    <>
      {shown && <div ref={ref} data-top={top} />}
      <output>{space}</output>
      <button type="button" onClick={measure}>
        Misura
      </button>
    </>
  );
}

const placeAt = (top: number) => {
  jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({ top } as DOMRect);
};

describe('useSpaceBelow', () => {
  beforeEach(() => {
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 844 });
  });
  afterEach(() => jest.restoreAllMocks());

  it('measures the space from the top of the element to the bottom of the screen', () => {
    placeAt(714);
    render(<Probe top={714} />);
    expect(screen.getByRole('status')).toHaveTextContent('130');
  });

  it('is 0 without the element, and measures it once it appears (the chat opens)', () => {
    placeAt(714);
    const { rerender } = render(<Probe top={714} shown={false} />);
    expect(screen.getByRole('status')).toHaveTextContent('0');
    rerender(<Probe top={714} />);
    expect(screen.getByRole('status')).toHaveTextContent('130');
    rerender(<Probe top={714} shown={false} />);
    expect(screen.getByRole('status')).toHaveTextContent('0');
  });

  it('measures again on demand: a slide-in animation moves it without resizing it', () => {
    placeAt(900); // still below the screen, sliding in
    render(<Probe top={900} />);
    expect(screen.getByRole('status')).toHaveTextContent('0');
    placeAt(714);
    act(() => screen.getByRole('button', { name: 'Misura' }).click());
    expect(screen.getByRole('status')).toHaveTextContent('130');
  });

  it('measures again when the element changes size', () => {
    placeAt(714);
    render(<Probe top={714} />);
    placeAt(664);
    act(() => observed?.([], {} as ResizeObserver));
    expect(screen.getByRole('status')).toHaveTextContent('180');
  });

  it('measures again when the screen changes (the keyboard opens)', () => {
    placeAt(714);
    render(<Probe top={714} />);
    placeAt(400);
    act(() => {
      window.dispatchEvent(new Event('resize'));
    });
    expect(screen.getByRole('status')).toHaveTextContent('444');
  });
});
