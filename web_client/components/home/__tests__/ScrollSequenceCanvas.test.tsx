import fs from 'fs';
import path from 'path';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { motionValue, useSpring } from 'framer-motion';
import { openChat } from '@/lib/chat-events';
import { SEQUENCE_DESKTOP_MEDIA, SYD_SEQUENCE_MANIFEST } from '@/lib/editorial/home-media';
import { SCROLL_SPRING } from '@/lib/m3-motion';
import { ScrollSequenceCanvas } from '../ScrollSequenceCanvas';

// jsdom has no layout: the tests set the scroll progress, and the spring passes it through
const mockProgress = motionValue(0);
jest.mock('framer-motion', () => ({
  ...jest.requireActual('framer-motion'),
  useScroll: () => ({ scrollYProgress: mockProgress }),
  useSpring: jest.fn((source: unknown) => source),
}));

jest.mock('@/lib/chat-events', () => ({
  openChat: jest.fn(),
}));

function mockMatchMedia(reducedMotion: boolean, desktop = true) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: jest.fn().mockImplementation((query: string) => ({
      matches: query.includes('prefers-reduced-motion') ? reducedMotion : desktop && query.includes('min-width: 1024px'),
      media: query,
      onchange: null,
      addEventListener: jest.fn(),
      removeEventListener: jest.fn(),
      addListener: jest.fn(),
      removeListener: jest.fn(),
      dispatchEvent: jest.fn(),
    })),
  });
}

describe('ScrollSequenceCanvas', () => {
  let getContextSpy: jest.SpyInstance;

  beforeEach(() => {
    jest.clearAllMocks();
    mockProgress.jump(0);
    mockMatchMedia(false);
    getContextSpy = jest
      .spyOn(HTMLCanvasElement.prototype, 'getContext')
      .mockReturnValue({
        clearRect: jest.fn(),
        drawImage: jest.fn(),
      } as unknown as CanvasRenderingContext2D);
  });

  afterEach(() => {
    getContextSpy.mockRestore();
  });

  it('has zero imports of gsap or three in source', () => {
    const sourcePath = path.resolve(__dirname, '..', 'ScrollSequenceCanvas.tsx');
    const source = fs.readFileSync(sourcePath, 'utf8');
    expect(source).not.toMatch(/from\s+['"]gsap(?:\/[^'"]*)?['"]/);
    expect(source).not.toMatch(/from\s+['"]three(?:\/[^'"]*)?['"]/);
  });

  it('follows the scroll with the same spring as the material words', () => {
    render(<ScrollSequenceCanvas />);
    expect(useSpring).toHaveBeenCalledWith(mockProgress, expect.objectContaining(SCROLL_SPRING));
  });

  it('renders unobstructed full-bleed canvas stage and reveals sudden Tratto di Matita beats only inside scroll windows', async () => {
    const user = userEvent.setup();
    const { container } = render(<ScrollSequenceCanvas />);

    const runway = container.querySelector('[data-sequence-runway]') as HTMLElement;
    const stage = container.querySelector('[data-full-bleed="true"]') as HTMLElement;
    const canvas = screen.getByRole('img', { name: /trasformazione architettonica/i });

    expect(runway).toBeInTheDocument();
    expect(stage).toBeInTheDocument();
    expect(canvas.tagName).toBe('CANVAS');
    expect(container.querySelector('[data-phase-panel]')).toBeNull();

    // FAB clearance on beat container (Review Focus #5)
    const beatOverlay = container.querySelector('[data-sequence-overlay]') as HTMLElement;
    expect(beatOverlay).toHaveClass('pr-16');

    // The picture covers the screen without browser bars, the texts stay in the part always visible
    expect(stage).toHaveClass('sticky', 'h-stage');
    expect(stage.className).not.toMatch(/[sd]vh/);
    expect(beatOverlay).toHaveClass('top-0', 'h-[100svh]', 'justify-end');

    const beats = ['01', '02', '03', '04'].map(
      (id) => container.querySelector(`[data-sequence-beat="${id}"]`) as HTMLElement,
    );
    const scrim = container.querySelector('[data-sequence-scrim]') as HTMLElement;
    expect(scrim.className).toContain('from-shade/90');
    expect(scrim.className).toContain('via-shade/70');

    const expectOnlyBeat = (active: number | null) => {
      beats.forEach((beat, index) => {
        const visible = index === active;
        expect(beat).toHaveAttribute('data-visible', String(visible));
        expect(beat).toHaveAttribute('aria-hidden', String(!visible));
        expect(beat.querySelector('button')).toHaveAttribute('tabindex', visible ? '0' : '-1');
        expect(
          beat.querySelector('[data-datum-variant="pencil"] [data-datum-line]'),
        ).toHaveAttribute('data-active', String(visible));
      });
      expect(scrim).toHaveAttribute('data-visible', String(active !== null));
    };
    const scrollTo = (progress: number) => act(() => mockProgress.set(progress));
    const expectCtaPrompt = async (beat: number, prompt: RegExp) => {
      await user.click(beats[beat].querySelector('button') as HTMLButtonElement);
      expect(openChat).toHaveBeenLastCalledWith(expect.stringMatching(prompt));
    };

    // First frame, before any scroll: the company
    expectOnlyBeat(0);
    await expectCtaPrompt(0, /società/i);

    // Still over Rome: design advice
    scrollTo(0.25);
    expectOnlyBeat(1);
    await expectCtaPrompt(1, /design/i);

    // Through the window, nothing over it
    scrollTo(0.4);
    expectOnlyBeat(null);

    // Just inside the sketched room: the quote
    scrollTo(0.44);
    expectOnlyBeat(2);
    await expectCtaPrompt(2, /preventivo/i);

    scrollTo(0.69);
    expectOnlyBeat(null);

    // The sketch becomes the finished room: the rendering
    scrollTo(0.88);
    expectOnlyBeat(3);
    await expectCtaPrompt(3, /rendering/i);

    scrollTo(0.99);
    expectOnlyBeat(null);

    // Back to the top, the first one is there again
    scrollTo(0);
    expectOnlyBeat(0);
  });

  it('picks poster and frames with the same query, which includes phones held sideways', () => {
    const { container } = render(<ScrollSequenceCanvas />);
    expect(container.querySelector('picture source')).toHaveAttribute('media', SEQUENCE_DESKTOP_MEDIA);
    expect(window.matchMedia).toHaveBeenCalledWith(SEQUENCE_DESKTOP_MEDIA);
    expect(SEQUENCE_DESKTOP_MEDIA).toContain('(min-aspect-ratio: 3/2)');
  });

  it('gives the tall runway only to visitors who accept motion', () => {
    const { container } = render(<ScrollSequenceCanvas />);
    const heights = [...container.querySelector('[data-sequence-runway]')!.classList].filter((name) =>
      name.includes('min-h-'),
    );
    expect(heights.length).toBeGreaterThan(0);
    heights.forEach((name) => expect(name).toMatch(/^motion-safe:/));
  });

  it('loads every other landscape frame on a phone held sideways', async () => {
    const fallback = window.matchMedia;
    window.matchMedia = ((query: string) => ({
      ...fallback(query),
      matches: query === SEQUENCE_DESKTOP_MEDIA,
    })) as typeof window.matchMedia;
    const requested: string[] = [];
    const pending: (() => void)[] = [];
    class FakeImage {
      onload: (() => void) | null = null;
      set src(url: string) {
        requested.push(url);
        pending.push(() => this.onload?.());
      }
    }
    const originalImage = window.Image;
    const originalObserver = window.IntersectionObserver;
    window.Image = FakeImage as unknown as typeof window.Image;
    // @ts-expect-error -- without the observer the frames load at once
    delete window.IntersectionObserver;

    try {
      render(<ScrollSequenceCanvas />);
      while (pending.length > 0) {
        await act(async () => pending.splice(0).forEach((load) => load()));
      }
      const indexes = requested
        .filter((url) => url.includes('/desktop/'))
        .map((url) => Number(/frame-(\d+)/.exec(url)?.[1]) - 1)
        .sort((a, b) => a - b);
      const last = SYD_SEQUENCE_MANIFEST.desktop.frameCount - 1;
      const even = Array.from({ length: last + 1 }, (_, i) => i).filter((i) => i % 2 === 0 || i === last);
      expect(indexes.filter((i, n) => indexes.indexOf(i) === n)).toEqual(even);
    } finally {
      window.Image = originalImage;
      window.IntersectionObserver = originalObserver;
    }
  });

  it('shows the beat of the new variant when it changes with the scroll at rest', () => {
    let matches = true;
    const listeners = new Set<() => void>();
    const desktopQuery = {
      get matches() {
        return matches;
      },
      addEventListener: (_: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
    };
    const fallback = window.matchMedia;
    window.matchMedia = ((query: string) =>
      query.includes('min-width: 1024px') ? desktopQuery : fallback(query)) as typeof window.matchMedia;

    const { container } = render(<ScrollSequenceCanvas />);
    const quote = container.querySelector('[data-sequence-beat="03"]');
    // Desktop is still crossing the window here, mobile is already in the room
    act(() => mockProgress.set(0.4));
    expect(quote).toHaveAttribute('data-visible', 'false');

    matches = false;
    act(() => listeners.forEach((listener) => listener()));
    expect(quote).toHaveAttribute('data-visible', 'true');
  });

  it('redraws at rest when a closer frame finishes loading', () => {
    const pending = new Map<number, () => void>();
    class FakeImage {
      complete = true;
      naturalWidth = 1280;
      naturalHeight = 720;
      onload: (() => void) | null = null;
      index = -1;
      set src(url: string) {
        this.index = Number(/frame-(\d+)/.exec(url)?.[1]) - 1;
        pending.set(this.index, () => this.onload?.());
      }
    }
    const originalImage = window.Image;
    const originalObserver = window.IntersectionObserver;
    window.Image = FakeImage as unknown as typeof Image;
    // @ts-expect-error -- without the API the component loads the frames at once
    delete window.IntersectionObserver;
    const drawImage = jest.fn();
    getContextSpy.mockReturnValue({ clearRect: jest.fn(), drawImage });

    try {
      render(<ScrollSequenceCanvas />);
      const canvas = screen.getByRole('img', { name: /trasformazione architettonica/i });
      Object.assign(canvas, { width: 1280, height: 720 });

      // At rest on frame 0, only the far last frame is there: then a closer one arrives
      const last = SYD_SEQUENCE_MANIFEST.desktop.frameCount - 1;
      act(() => pending.get(last)?.());
      expect(drawImage.mock.lastCall?.[0].index).toBe(last);
      act(() => pending.get(0)?.());
      expect(drawImage.mock.lastCall?.[0].index).toBe(0);
    } finally {
      window.Image = originalImage;
      window.IntersectionObserver = originalObserver;
    }
  });

  it.each([
    ['desktop', true],
    ['mobile', false],
  ])('never overlaps two frames on %s, while moving or at rest', async (variant, desktop) => {
    mockMatchMedia(false, desktop);
    const pending: (() => void)[] = [];
    class FakeImage {
      complete = true;
      naturalWidth = 480;
      naturalHeight = 854;
      onload: (() => void) | null = null;
      index = -1;
      set src(url: string) {
        if (!url.includes(`/${variant}/`)) return;
        this.index = Number(/frame-(\d+)/.exec(url)?.[1]) - 1;
        pending.push(() => this.onload?.());
      }
    }
    const originalImage = window.Image;
    const originalObserver = window.IntersectionObserver;
    window.Image = FakeImage as unknown as typeof Image;
    // @ts-expect-error -- without the API the component loads the frames at once
    delete window.IntersectionObserver;
    const ctx = { clearRect: jest.fn(), drawImage: jest.fn(), globalAlpha: 1 };
    const alphas: number[] = [];
    ctx.drawImage.mockImplementation(() => alphas.push(ctx.globalAlpha));
    getContextSpy.mockReturnValue(ctx);

    try {
      render(<ScrollSequenceCanvas />);
      const canvas = screen.getByRole('img', { name: /trasformazione architettonica/i });
      Object.assign(canvas, { width: 480, height: 854 });
      // The frames load in batches, each one requested when the previous is done
      let loaded = 0;
      while (pending.length > 0) {
        loaded += pending.length;
        await act(async () => pending.splice(0).forEach((load) => load()));
      }

      const { frameCount } = SYD_SEQUENCE_MANIFEST[variant as 'desktop' | 'mobile'];
      expect(loaded).toBe(frameCount);

      // A slow scroll to the end and back shows every frame, one at a time and in order
      const all = Array.from({ length: frameCount }, (_, index) => index);
      const steps = Array.from({ length: 2001 }, (_, step) => step / 2000);
      const drawn = () => ctx.drawImage.mock.calls.map(([image]) => image.index);
      ctx.drawImage.mockClear();
      act(() => steps.forEach((progress) => mockProgress.set(progress)));
      expect(drawn()).toEqual(all.slice(1));
      ctx.drawImage.mockClear();
      act(() => steps.reverse().forEach((progress) => mockProgress.set(progress)));
      expect(drawn()).toEqual(all.slice(0, -1).reverse());
      expect(new Set(alphas)).toEqual(new Set([1]));
    } finally {
      window.Image = originalImage;
      window.IntersectionObserver = originalObserver;
    }
  });

  it('stays on the last frame, without texts, while the page turns back to the hero', async () => {
    const pending = new Map<number, () => void>();
    class FakeImage {
      complete = true;
      naturalWidth = 1280;
      naturalHeight = 720;
      onload: (() => void) | null = null;
      index = -1;
      set src(url: string) {
        this.index = Number(/frame-(\d+)/.exec(url)?.[1]) - 1;
        pending.set(this.index, () => this.onload?.());
      }
    }
    const original = {
      Image: window.Image,
      IntersectionObserver: window.IntersectionObserver,
      scrollTo: window.scrollTo,
    };
    window.Image = FakeImage as unknown as typeof Image;
    // @ts-expect-error -- without the API the component loads the frames at once
    delete window.IntersectionObserver;
    const drawImage = jest.fn();
    getContextSpy.mockReturnValue({ clearRect: jest.fn(), drawImage });

    const screenHeight = window.innerHeight;
    const runwayHeight = screenHeight * 5;
    const last = SYD_SEQUENCE_MANIFEST.desktop.frameCount - 1;
    const shownDuringTurn: number[] = [];

    try {
      const { container } = render(<ScrollSequenceCanvas />);
      const runway = container.querySelector('[data-sequence-runway]') as HTMLElement;
      const stage = container.querySelector('[data-full-bleed="true"]') as HTMLElement;
      const canvas = screen.getByRole('img', { name: /trasformazione architettonica/i });
      Object.assign(canvas, { width: 1280, height: 720 });
      Object.defineProperty(stage, 'offsetHeight', { value: screenHeight });
      act(() => {
        pending.get(0)?.();
        pending.get(last)?.();
      });

      // The hero is one screen tall: progress follows the position as useScroll does in a browser
      let y = 0;
      const shown = () => drawImage.mock.lastCall?.[0].index;
      const moveTo = (next: number) => {
        y = next;
        mockProgress.set(Math.max(0, Math.min(1, (y - screenHeight) / (runwayHeight - screenHeight))));
        window.dispatchEvent(new Event('scroll'));
      };
      runway.getBoundingClientRect = () =>
        ({ top: screenHeight - y, bottom: screenHeight + runwayHeight - y, height: runwayHeight }) as DOMRect;
      window.scrollTo = (({ top }: ScrollToOptions) => {
        moveTo(top ?? 0);
        shownDuringTurn.push(shown());
        expect(container.querySelector('[data-sequence-beat][data-visible="true"]')).toBeNull();
      }) as typeof window.scrollTo;

      act(() => moveTo(runwayHeight + screenHeight));
      expect(shown()).toBe(last);
      act(() => moveTo(runwayHeight - screenHeight / 2));

      await waitFor(() => expect(y).toBe(0), { timeout: 3000 });
      expect(new Set(shownDuringTurn)).toEqual(new Set([last]));
      // Ready to play from the start on the way down
      await waitFor(() => expect(shown()).toBe(0));
      expect(container.querySelector('[data-sequence-beat="01"]')).toHaveAttribute('data-visible', 'true');
    } finally {
      Object.assign(window, original);
    }
  });

  it('collapses sticky runway and renders static finished plate + stacked statements under prefers-reduced-motion', () => {
    mockMatchMedia(true);
    const addEventSpy = jest.spyOn(window, 'addEventListener');

    const { container } = render(<ScrollSequenceCanvas />);

    expect(container.querySelector('[data-sequence-runway]')).toBeNull();
    expect(container.querySelector('canvas')).toBeNull();
    expect(container.innerHTML).not.toContain('min-h-[520svh]');

    const img = container.querySelector('img');
    expect(img).toHaveAttribute('src', '/editorial/syd-sequence/desktop-finished.webp');

    expect(screen.getByText(/Conosci SYD/i)).toBeInTheDocument();
    expect(screen.getByText(/Idee su misura/i)).toBeInTheDocument();
    expect(screen.getByText(/Dalla foto al computo trasparente/i)).toBeInTheDocument();
    expect(screen.getByText(/Vedi la tua casa prima del cantiere/i)).toBeInTheDocument();

    const scrollListeners = addEventSpy.mock.calls.filter(([event]) => event === 'scroll');
    expect(scrollListeners).toHaveLength(0);
    addEventSpy.mockRestore();
  });
});
