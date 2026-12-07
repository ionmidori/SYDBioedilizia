import fs from 'fs';
import path from 'path';
import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { openChat } from '@/lib/chat-events';
import { SYD_SEQUENCE_MANIFEST } from '@/lib/editorial/home-media';
import { ScrollSequenceCanvas } from '../ScrollSequenceCanvas';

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
    mockMatchMedia(false);
    Object.defineProperty(window, 'innerHeight', { writable: true, value: 1000 });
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

    const beatOne = container.querySelector('[data-sequence-beat="01"]') as HTMLElement;
    const beatTwo = container.querySelector('[data-sequence-beat="02"]') as HTMLElement;
    const scrim = container.querySelector('[data-sequence-scrim]') as HTMLElement;
    expect(scrim.className).toContain('from-shade/90');
    expect(scrim.className).toContain('via-shade/70');

    const setScrollProgress = (progress: number) => {
      // Runway height = 3000, viewport height = 1000 -> scrollable span = 2000 -> top = -progress * 2000
      jest.spyOn(runway, 'getBoundingClientRect').mockReturnValue({
        top: -progress * 2000,
        bottom: 3000 - progress * 2000,
        height: 3000,
        width: 1440,
        left: 0,
        right: 1440,
        x: 0,
        y: -progress * 2000,
        toJSON: () => ({}),
      });
      act(() => {
        fireEvent.scroll(window);
      });
    };

    // 0.05 -> entry pure video
    setScrollProgress(0.05);
    expect(beatOne).toHaveAttribute('data-visible', 'false');
    expect(beatOne).toHaveAttribute('aria-hidden', 'true');
    expect(beatTwo).toHaveAttribute('data-visible', 'false');
    expect(scrim).toHaveAttribute('data-visible', 'false');
    expect(beatOne.querySelector('button')).toHaveAttribute('tabindex', '-1');

    // 0.40 -> still the drone flight, nothing over it
    setScrollProgress(0.4);
    expect(scrim).toHaveAttribute('data-visible', 'false');

    // 0.66 -> Beat 1 (rendering) visible with active pencil DatumConnector
    setScrollProgress(0.66);
    expect(beatOne).toHaveAttribute('data-visible', 'true');
    expect(beatOne).toHaveAttribute('aria-hidden', 'false');
    expect(beatOne.querySelector('[data-datum-variant="pencil"] [data-datum-line]')).toHaveAttribute(
      'data-active',
      'true',
    );
    expect(beatTwo).toHaveAttribute('data-visible', 'false');
    expect(scrim).toHaveAttribute('data-visible', 'true');

    const beatOneCta = beatOne.querySelector('button') as HTMLButtonElement;
    expect(beatOneCta).toHaveAttribute('tabindex', '0');
    await user.click(beatOneCta);
    expect(openChat).toHaveBeenLastCalledWith(expect.stringMatching(/rendering/i));

    // 0.78 -> mid-transition pure video
    setScrollProgress(0.78);
    expect(beatOne).toHaveAttribute('data-visible', 'false');
    expect(beatTwo).toHaveAttribute('data-visible', 'false');
    expect(scrim).toHaveAttribute('data-visible', 'false');

    // 0.88 -> Beat 2 (quote) visible
    setScrollProgress(0.88);
    expect(beatTwo).toHaveAttribute('data-visible', 'true');
    expect(beatOne).toHaveAttribute('data-visible', 'false');
    expect(scrim).toHaveAttribute('data-visible', 'true');

    const beatTwoCta = beatTwo.querySelector('button') as HTMLButtonElement;
    await user.click(beatTwoCta);
    expect(openChat).toHaveBeenLastCalledWith(expect.stringMatching(/preventivo/i));

    // 0.99 -> exit pure video
    setScrollProgress(0.99);
    expect(beatOne).toHaveAttribute('data-visible', 'false');
    expect(beatTwo).toHaveAttribute('data-visible', 'false');
    expect(scrim).toHaveAttribute('data-visible', 'false');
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
      act(() => pending.get(136)?.());
      expect(drawImage.mock.lastCall?.[0].index).toBe(136);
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
    const ticks: FrameRequestCallback[] = [];
    const rafSpy = jest
      .spyOn(window, 'requestAnimationFrame')
      .mockImplementation((callback) => ticks.push(callback));

    try {
      const { container } = render(<ScrollSequenceCanvas />);
      const canvas = screen.getByRole('img', { name: /trasformazione architettonica/i });
      Object.assign(canvas, { width: 480, height: 854 });
      // The frames load in batches, each one requested when the previous is done
      let loaded = 0;
      while (pending.length > 0) {
        loaded += pending.length;
        await act(async () => pending.splice(0).forEach((load) => load()));
      }

      const runway = container.querySelector('[data-sequence-runway]') as HTMLElement;
      // Lands between the first two frames, closer to the first
      const { frameCount } = SYD_SEQUENCE_MANIFEST[variant as 'desktop' | 'mobile'];
      expect(loaded).toBe(frameCount);
      const top = -(0.4 / (frameCount - 1)) * 2000;
      const rect = { top, height: 3000 } as DOMRect;
      const rectSpy = jest.spyOn(runway, 'getBoundingClientRect').mockReturnValue(rect);
      const runToRest = () => {
        act(() => {
          fireEvent.scroll(window);
        });
        for (let now = 0; ticks.length > 0 && now < 5000; now += 16) ticks.shift()?.(now);
        expect(ticks).toHaveLength(0);
      };
      runToRest();
      expect(ctx.drawImage.mock.lastCall?.[0].index).toBe(0);

      // The whole way to the last frame and back
      rectSpy.mockReturnValue({ top: -2000, height: 3000 } as DOMRect);
      runToRest();
      expect(ctx.drawImage.mock.lastCall?.[0].index).toBe(frameCount - 1);
      rectSpy.mockReturnValue(rect);
      runToRest();
      expect(ctx.drawImage.mock.lastCall?.[0].index).toBe(0);
      expect(new Set(alphas)).toEqual(new Set([1]));
    } finally {
      rafSpy.mockRestore();
      window.Image = originalImage;
      window.IntersectionObserver = originalObserver;
    }
  });

  it('collapses sticky runway and renders static finished plate + stacked statements under prefers-reduced-motion', () => {
    mockMatchMedia(true);
    const addEventSpy = jest.spyOn(window, 'addEventListener');

    const { container } = render(<ScrollSequenceCanvas />);

    expect(container.querySelector('[data-sequence-runway]')).toBeNull();
    expect(container.querySelector('canvas')).toBeNull();
    expect(container.innerHTML).not.toContain('min-h-[260svh]');

    const img = container.querySelector('img');
    expect(img).toHaveAttribute('src', '/editorial/syd-sequence/desktop-finished.webp');

    expect(screen.getByText(/Dalla foto al computo trasparente/i)).toBeInTheDocument();
    expect(screen.getByText(/Vedi la tua casa prima del cantiere/i)).toBeInTheDocument();

    const scrollListeners = addEventSpy.mock.calls.filter(([event]) => event === 'scroll');
    expect(scrollListeners).toHaveLength(0);
    addEventSpy.mockRestore();
  });
});
