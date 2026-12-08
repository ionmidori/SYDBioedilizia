import { act, render, waitFor } from '@testing-library/react';
import { useRef } from 'react';
import { usePageTurnUp } from '../usePageTurnUp';

// jsdom has no layout: hero (one screen), runway of the video, then the rest of the page
const SCREEN = 800;
const RUNWAY_TOP = 800;
const RUNWAY_HEIGHT = 4000;
let runwayHeight = RUNWAY_HEIGHT;
/** Scroll position where the last frame fills the screen, just before the next section shows. */
const LAST_FRAME = RUNWAY_TOP + RUNWAY_HEIGHT - SCREEN;

let scrollY = 0;
const positions: number[] = [];
const onHoldChange = jest.fn();

function Page() {
  const runwayRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  usePageTurnUp({ runwayRef, stageRef, onHoldChange });
  return (
    <div ref={runwayRef} data-testid="runway">
      <div ref={stageRef} data-testid="stage" />
    </div>
  );
}

function renderPage() {
  const view = render(<Page />);
  const runway = view.getByTestId('runway');
  runway.getBoundingClientRect = () =>
    ({
      top: RUNWAY_TOP - scrollY,
      bottom: RUNWAY_TOP + runwayHeight - scrollY,
      height: runwayHeight,
    }) as DOMRect;
  Object.defineProperty(view.getByTestId('stage'), 'offsetHeight', { value: SCREEN });
  return view;
}

const userScrollsTo = (y: number) =>
  act(() => {
    scrollY = y;
    window.dispatchEvent(new Event('scroll'));
  });

const isTurning = () => document.documentElement.hasAttribute('data-page-turn');

describe('usePageTurnUp', () => {
  const originalScrollTo = window.scrollTo;

  beforeEach(() => {
    scrollY = 0;
    runwayHeight = RUNWAY_HEIGHT;
    positions.length = 0;
    onHoldChange.mockClear();
    Object.defineProperty(window, 'scrollY', { configurable: true, get: () => scrollY });
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: SCREEN });
    window.scrollTo = ((options: ScrollToOptions) => {
      // The page scrolls smoothly by default (base.css): each step must opt out
      expect(options.behavior).toBe('instant');
      scrollY = options.top ?? 0;
      positions.push(scrollY);
      window.dispatchEvent(new Event('scroll'));
    }) as typeof window.scrollTo;
  });

  afterEach(() => {
    window.scrollTo = originalScrollTo;
  });

  it('turns the whole page to the hero when the visitor comes back from the next section', async () => {
    renderPage();
    userScrollsTo(LAST_FRAME + SCREEN);
    expect(onHoldChange.mock.calls).toEqual([[true]]);

    userScrollsTo(LAST_FRAME - 200);
    expect(isTurning()).toBe(true);

    await waitFor(() => expect(isTurning()).toBe(false), { timeout: 3000 });
    expect(scrollY).toBe(0);
    // It starts from the top of the runway: the frames in between are never crossed
    expect(positions[0]).toBe(RUNWAY_TOP);
    expect(Math.max(...positions)).toBe(RUNWAY_TOP);
    expect(positions).toEqual([...positions].sort((a, b) => b - a));
    expect(onHoldChange.mock.calls).toEqual([[true], [false]]);
  });

  it('rests on the last frame until the visitor scrolls further', () => {
    renderPage();
    userScrollsTo(LAST_FRAME + SCREEN);
    userScrollsTo(LAST_FRAME + 10);
    userScrollsTo(LAST_FRAME);
    expect(isTurning()).toBe(false);
    expect(onHoldChange.mock.calls).toEqual([[true]]);
  });

  it('leaves the scroll alone when the visitor goes back from inside the video', () => {
    renderPage();
    userScrollsTo(LAST_FRAME);
    userScrollsTo(LAST_FRAME - 300);
    userScrollsTo(RUNWAY_TOP);
    expect(onHoldChange).not.toHaveBeenCalled();
    expect(positions).toEqual([]);
  });

  it('counts a glimpse of the next section as still being in the video', () => {
    renderPage();
    userScrollsTo(LAST_FRAME + SCREEN * 0.3);
    userScrollsTo(LAST_FRAME - 300);
    expect(onHoldChange).not.toHaveBeenCalled();
    expect(positions).toEqual([]);
  });

  it('plays the video normally again after the turn', async () => {
    renderPage();
    userScrollsTo(LAST_FRAME + SCREEN);
    userScrollsTo(LAST_FRAME - 200);
    await waitFor(() => expect(isTurning()).toBe(false), { timeout: 3000 });
    positions.length = 0;

    userScrollsTo(RUNWAY_TOP + 1500);
    userScrollsTo(RUNWAY_TOP + 900);
    expect(isTurning()).toBe(false);
    expect(positions).toEqual([]);
  });

  it('leaves the visitor at the top after a jump straight there, without smooth scrolling', () => {
    renderPage();
    userScrollsTo(LAST_FRAME + SCREEN * 3);
    userScrollsTo(0);
    expect(isTurning()).toBe(false);
    expect(positions).toEqual([]);
    expect(onHoldChange.mock.calls).toEqual([[true], [false]]);
  });

  it('does not turn the page when a rotation or a taller window makes the runway longer', () => {
    renderPage();
    userScrollsTo(LAST_FRAME + SCREEN);
    runwayHeight += 1800;
    act(() => void window.dispatchEvent(new Event('resize')));
    userScrollsTo(LAST_FRAME + SCREEN + 10);
    expect(isTurning()).toBe(false);
    expect(onHoldChange.mock.calls).toEqual([[true], [false]]);
  });

  it('keeps the hold when only the browser bars change the height', () => {
    renderPage();
    userScrollsTo(LAST_FRAME + SCREEN);
    act(() => void window.dispatchEvent(new Event('resize')));
    expect(onHoldChange.mock.calls).toEqual([[true]]);
  });

  it('gives the scroll back if the visitor leaves the page during the turn', () => {
    const { unmount } = renderPage();
    userScrollsTo(LAST_FRAME + SCREEN);
    userScrollsTo(LAST_FRAME - 200);
    expect(isTurning()).toBe(true);
    unmount();
    expect(isTurning()).toBe(false);
  });

  it('knows it starts below the video after a reload', () => {
    scrollY = LAST_FRAME + SCREEN * 3;
    renderPage();
    userScrollsTo(LAST_FRAME + SCREEN * 3 - 1);
    expect(onHoldChange.mock.calls).toEqual([[true]]);
  });
});
