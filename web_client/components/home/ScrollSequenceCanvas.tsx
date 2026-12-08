'use client';

import { useCallback, useEffect, useRef, useState, type ReactElement } from 'react';
import { useMotionValueEvent, useScroll, useSpring } from 'framer-motion';
import { ArrowRight } from 'lucide-react';
import { DatumConnector } from '@/components/home/DatumConnector';
import { useMediaQuery } from '@/hooks/use-media-query';
import { usePageTurnUp } from '@/hooks/usePageTurnUp';
import { openChat } from '@/lib/chat-events';
import {
  SEQUENCE_DESKTOP_MEDIA,
  SYD_SEQUENCE_MANIFEST,
  getActiveSequenceBeat,
  getSequenceFrameIndex,
  getSequenceFrameUrl,
  type SequenceVariant,
} from '@/lib/editorial/home-media';
import { SCROLL_SPRING } from '@/lib/m3-motion';
import { cn } from '@/lib/utils';

// Motion's default rest threshold is worth about one frame here: the stop would show a small jump
const SEQUENCE_SPRING = {
  ...SCROLL_SPRING,
  restDelta: 0.0005,
  restSpeed: 0.001,
  skipInitialAnimation: true,
} as const;
const PRELOAD_BATCH_SIZE = 8;
const PRELOAD_COARSE_STEP = 6;
const MOBILE_URL_BAR_RESIZE_THRESHOLD_PX = 140;

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

function drawCoverImage(
  ctx: CanvasRenderingContext2D,
  img: HTMLImageElement,
  canvasWidth: number,
  canvasHeight: number,
): void {
  const imgWidth = img.naturalWidth || img.width;
  const imgHeight = img.naturalHeight || img.height;
  if (!imgWidth || !imgHeight || !canvasWidth || !canvasHeight) return;

  const imgRatio = imgWidth / imgHeight;
  const canvasRatio = canvasWidth / canvasHeight;

  let sx = 0;
  let sy = 0;
  let sw = imgWidth;
  let sh = imgHeight;

  if (imgRatio > canvasRatio) {
    sw = imgHeight * canvasRatio;
    sx = (imgWidth - sw) * 0.5;
  } else {
    sh = imgWidth / canvasRatio;
    sy = (imgHeight - sh) * 0.5;
  }

  ctx.clearRect(0, 0, canvasWidth, canvasHeight);
  ctx.drawImage(img, sx, sy, sw, sh, 0, 0, canvasWidth, canvasHeight);
}

function findNearestLoaded(
  frames: (HTMLImageElement | null)[],
  targetIndex: number,
): HTMLImageElement | null {
  const clamped = clamp(targetIndex, 0, frames.length - 1);
  const direct = frames[clamped];
  if (direct && direct.complete && direct.naturalWidth > 0) {
    return direct;
  }
  for (let offset = 1; offset < frames.length; offset++) {
    const lower = frames[clamped - offset];
    if (lower && lower.complete && lower.naturalWidth > 0) {
      return lower;
    }
    const upper = frames[clamped + offset];
    if (upper && upper.complete && upper.naturalWidth > 0) {
      return upper;
    }
  }
  return null;
}

function StaticSequence(): ReactElement {
  return (
    <section
      aria-label="Dal rilievo al progetto finito"
      className="bg-canvas text-ink border-b border-line"
    >
      <div className="w-full overflow-clip bg-shade">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={SYD_SEQUENCE_MANIFEST.desktopFallbackUrl}
          alt="Trasformazione architettonica SYD dallo schizzo allo spazio completato"
          width={SYD_SEQUENCE_MANIFEST.desktop.width}
          height={SYD_SEQUENCE_MANIFEST.desktop.height}
          loading="lazy"
          decoding="async"
          className="h-[52svh] w-full object-cover md:h-[68svh]"
        />
      </div>

      <div className="container mx-auto px-4 md:px-6 py-14 md:py-20">
        <div className="grid grid-cols-1 gap-10 md:grid-cols-2 md:gap-12 xl:grid-cols-4">
          {SYD_SEQUENCE_MANIFEST.beats.map((beat) => (
            <div key={beat.id} className="border-t border-line pt-6">
              <DatumConnector variant="horizontal" className="mb-4" />
              <p className="text-xs font-medium uppercase tracking-[0.14em] text-ink-muted">
                {beat.eyebrow}
              </p>
              <h2 className="mt-2 font-serif text-2xl sm:text-3xl font-normal tracking-[-0.02em] text-ink">
                {beat.title}
              </h2>
              <p className="mt-3 max-w-md text-base font-light leading-relaxed text-ink-muted">
                {beat.subtitle}
              </p>
              <button
                type="button"
                onClick={() => openChat(beat.chatPrompt)}
                className="mt-5 inline-flex min-h-11 items-center gap-2 text-sm font-medium text-primary-ink underline-offset-8 [@media(hover:hover)]:hover:underline cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
              >
                <span>{beat.ctaLabel}</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

/**
 * Pure full-bleed scroll-scrubbed architectural transformation sequence.
 * Driven by native `position: sticky` and the same Motion scroll spring as the
 * material words in `WhatWeDo` (zero GSAP, zero Three.js).
 * Editorial typography appears suddenly with a "Tratto di Matita" hairline only
 * inside the four scroll beat windows (company, design advice, quote, rendering),
 * leaving the window crossing, the change of beat and the exit unobstructed.
 * Going back up from the next section turns the page to the hero instead of rewinding
 * the frames (`usePageTurnUp`); from inside the video they rewind with the scroll.
 */
export function ScrollSequenceCanvas(): ReactElement {
  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  return reducedMotion ? <StaticSequence /> : <ScrubbedSequence />;
}

function ScrubbedSequence(): ReactElement {
  const runwayRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  const [variant, setVariant] = useState<SequenceVariant>('desktop');
  // One beat per variant: the variant is known only after mount, when the scroll may be at rest
  const [beats, setBeats] = useState<Record<SequenceVariant, number | null>>({
    mobile: 0,
    desktop: 0,
  });
  const activeBeat = beats[variant];
  const [shouldLoadFrames, setShouldLoadFrames] = useState(false);

  const framesRef = useRef<(HTMLImageElement | null)[]>([]);
  const currentFrameRef = useRef(0);
  const heldOnLastFrameRef = useRef(false);

  const { scrollYProgress } = useScroll({
    target: runwayRef,
    offset: ['start start', 'end end'],
  });
  const smoothProgress = useSpring(scrollYProgress, SEQUENCE_SPRING);

  // Sync desktop/mobile media query
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;

    const desktopQuery = window.matchMedia(SEQUENCE_DESKTOP_MEDIA);

    const updateVariant = () => setVariant(desktopQuery.matches ? 'desktop' : 'mobile');

    updateVariant();

    desktopQuery.addEventListener?.('change', updateVariant);

    return () => {
      desktopQuery.removeEventListener?.('change', updateVariant);
    };
  }, []);

  const drawNearestLoadedFrame = useCallback((frameIndex: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const frames = framesRef.current;
    if (frames.length === 0) return;

    // Always one whole frame: the camera moves between frames, so blending two of them
    // shows a double image. Smoothness comes from the number of frames.
    const img = findNearestLoaded(frames, frameIndex);
    if (img) drawCoverImage(ctx, img, canvas.width, canvas.height);
  }, []);

  const resizeCanvas = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dprCap = variant === 'desktop' ? 2 : 1.5;
    const dpr = Math.min(window.devicePixelRatio || 1, dprCap);
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(1, Math.round(rect.width * dpr));
    const height = Math.max(1, Math.round(rect.height * dpr));

    const widthChanged = canvas.width !== width;
    const heightDelta = Math.abs(canvas.height - height);

    // Ignore minor mobile URL-bar height shifts mid-scroll to avoid clearing & flashing the canvas
    if (
      !widthChanged &&
      variant === 'mobile' &&
      heightDelta < MOBILE_URL_BAR_RESIZE_THRESHOLD_PX * dpr
    ) {
      return;
    }

    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    drawNearestLoadedFrame(currentFrameRef.current);
  }, [drawNearestLoadedFrame, variant]);

  // Frames load once the runway really enters the viewport: it starts right under the 100svh
  // hero, so any positive margin would download the sequence for visitors who never scroll
  useEffect(() => {
    // The first client render still has reducedMotion false: do not start the download
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;

    const el = runwayRef.current;
    if (!el || typeof IntersectionObserver === 'undefined') {
      setShouldLoadFrames(true);
      return;
    }

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setShouldLoadFrames(true);
          observer.disconnect();
        }
      },
      { rootMargin: '-1px 0px' },
    );

    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Preload WebP sequence frames: frame 0 + last first, then batched remainder
  useEffect(() => {
    if (!shouldLoadFrames) return;

    const spec = SYD_SEQUENCE_MANIFEST[variant];
    const total = spec.frameCount;
    const images: (HTMLImageElement | null)[] = Array.from({ length: total }, () => null);
    framesRef.current = images;

    // A phone held sideways gets every other landscape frame: about the weight of the portrait set
    const isLargeScreen = window.matchMedia?.('(min-width: 1024px)').matches ?? true;
    const frameStep = variant === 'desktop' && !isLargeScreen ? 2 : 1;

    let cancelled = false;

    const loadIndex = (index: number): Promise<void> =>
      new Promise((resolve) => {
        if (cancelled) {
          resolve();
          return;
        }
        const img = new window.Image();
        img.decoding = 'async';
        img.fetchPriority = 'low';
        img.onload = () => {
          const commitFrame = () => {
            if (!cancelled) {
              const distance = Math.abs(currentFrameRef.current - index);
              const isNearest = images.every(
                (frame, i) => !frame || Math.abs(currentFrameRef.current - i) >= distance,
              );
              images[index] = img;
              if (isNearest) {
                drawNearestLoadedFrame(currentFrameRef.current);
              }
            }
            resolve();
          };
          // Pre-decode off the main thread so drawImage never causes a mobile scroll hitch
          if (typeof img.decode === 'function') {
            img.decode().then(commitFrame, commitFrame);
          } else {
            commitFrame();
          }
        };
        img.onerror = () => resolve();
        img.src = getSequenceFrameUrl(variant, index);
      });

    const loadAll = async () => {
      await Promise.all([loadIndex(0), loadIndex(total - 1)]);
      // Coarse pass first, so a fast scroll finds a close frame while the rest still loads
      const inner = Array.from({ length: total - 2 }, (_, i) => i + 1).filter(
        (i) => i % frameStep === 0,
      );
      const remaining = [
        ...inner.filter((i) => i % PRELOAD_COARSE_STEP === 0),
        ...inner.filter((i) => i % PRELOAD_COARSE_STEP !== 0),
      ];
      for (let i = 0; i < remaining.length; i += PRELOAD_BATCH_SIZE) {
        if (cancelled) break;
        const batch = remaining.slice(i, i + PRELOAD_BATCH_SIZE);
        await Promise.all(batch.map(loadIndex));
      }
    };

    void loadAll();

    return () => {
      cancelled = true;
    };
  }, [drawNearestLoadedFrame, shouldLoadFrames, variant]);

  // Picture and texts follow the same smoothed progress, so they stay in step
  const showProgress = () => {
    const progress = heldOnLastFrameRef.current ? 1 : smoothProgress.get();
    const frameIndex = getSequenceFrameIndex(variant, progress);
    if (frameIndex !== currentFrameRef.current) {
      currentFrameRef.current = frameIndex;
      drawNearestLoadedFrame(frameIndex);
    }
    const mobile = getActiveSequenceBeat('mobile', progress);
    const desktop = getActiveSequenceBeat('desktop', progress);
    setBeats((prev) =>
      prev.mobile === mobile && prev.desktop === desktop ? prev : { mobile, desktop },
    );
  };
  useMotionValueEvent(smoothProgress, 'change', showProgress);

  usePageTurnUp({
    runwayRef,
    stageRef,
    onHoldChange: (held) => {
      heldOnLastFrameRef.current = held;
      showProgress();
    },
  });

  useEffect(() => {
    // The two variants have different frame counts: the same progress is another index
    const progress = heldOnLastFrameRef.current ? 1 : smoothProgress.get();
    currentFrameRef.current = getSequenceFrameIndex(variant, progress);
    resizeCanvas();
    window.addEventListener('resize', resizeCanvas, { passive: true });
    return () => window.removeEventListener('resize', resizeCanvas);
  }, [resizeCanvas, smoothProgress, variant]);

  const hasActiveBeat = activeBeat !== null;

  return (
    <section
      aria-label="Dal rilievo al progetto finito"
      className="relative w-full bg-shade"
    >
      <div
        ref={runwayRef}
        data-sequence-runway
        className="relative w-full motion-safe:min-h-[360svh] motion-safe:lg:min-h-[520svh] motion-safe:[@media(min-aspect-ratio:3/2)]:min-h-[max(520svh,2600px)]"
      >
        <div
          ref={stageRef}
          data-full-bleed="true"
          className="sticky top-0 h-stage w-full overflow-clip bg-shade"
        >
          {/* First frame as poster: the stage is never blank while the sequence loads */}
          <picture>
            <source media={SEQUENCE_DESKTOP_MEDIA} srcSet={getSequenceFrameUrl('desktop', 0)} />
            <img
              src={getSequenceFrameUrl('mobile', 0)}
              alt=""
              loading="lazy"
              decoding="async"
              className="absolute inset-0 h-full w-full object-cover"
            />
          </picture>
          <canvas
            ref={canvasRef}
            role="img"
            aria-label="Sequenza di trasformazione architettonica SYD: dallo schizzo progettuale alla stanza ristrutturata"
            className="relative block h-full w-full"
          />

          {/* Bottom gradient scrim appears ONLY during active beat windows */}
          <div
            data-sequence-scrim
            data-visible={hasActiveBeat ? 'true' : 'false'}
            aria-hidden="true"
            className={cn(
              'pointer-events-none absolute inset-x-0 bottom-0 h-[max(65%,40rem)] lg:h-[65%] bg-gradient-to-t from-shade/90 via-shade/70 to-transparent transition-opacity duration-[240ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
              hasActiveBeat ? 'opacity-100' : 'opacity-0',
            )}
          />

          {/* Unboxed borderless editorial typography revealed at exact scroll thresholds.
              Inside 100svh, not the taller stage: the browser bars never cover the button. */}
          <div
            data-sequence-overlay
            className="pointer-events-none absolute inset-x-0 top-0 z-10 flex h-[100svh] flex-col justify-end pb-[calc(2rem+env(safe-area-inset-bottom))] md:pb-14 [@media(max-height:500px)]:pb-[calc(1rem+env(safe-area-inset-bottom))] pr-16 md:pr-0"
          >
            <div className="container mx-auto px-4 md:px-6">
              <div className="relative max-w-xl">
                {SYD_SEQUENCE_MANIFEST.beats.map((beat, index) => {
                  const isActive = activeBeat === index;
                  return (
                    <div
                      key={beat.id}
                      data-sequence-beat={beat.id}
                      data-visible={isActive ? 'true' : 'false'}
                      aria-hidden={!isActive}
                      className={cn(
                        'absolute inset-x-0 bottom-0 transition-[opacity,transform] duration-[240ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
                        isActive
                          ? 'pointer-events-auto opacity-100 translate-y-0'
                          : 'pointer-events-none opacity-0 translate-y-3',
                      )}
                    >
                      <div className="mb-3 [@media(max-height:500px)]:mb-1.5 flex items-center gap-3">
                        <DatumConnector
                          variant="pencil"
                          tone="on-scrim"
                          active={isActive}
                        />
                        <span className="text-xs font-medium uppercase tracking-[0.14em] text-on-scrim">
                          {beat.eyebrow}
                        </span>
                      </div>

                      <h2 className="font-serif text-3xl sm:text-4xl lg:text-5xl [@media(max-height:500px)]:text-2xl font-normal tracking-[-0.02em] leading-[1.1] text-on-scrim text-balance">
                        {beat.title}
                      </h2>

                      <p className="mt-3 [@media(max-height:500px)]:mt-1.5 max-w-md font-sans text-sm sm:text-base [@media(max-height:500px)]:text-sm font-light leading-relaxed text-on-scrim">
                        {beat.subtitle}
                      </p>

                      <button
                        type="button"
                        tabIndex={isActive ? 0 : -1}
                        disabled={!isActive}
                        onClick={() => openChat(beat.chatPrompt)}
                        className="group mt-5 [@media(max-height:500px)]:mt-1 inline-flex min-h-11 items-center gap-2 text-sm font-medium text-on-scrim underline-offset-8 decoration-on-scrim transition-opacity [@media(hover:hover)]:hover:underline cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <span>{beat.ctaLabel}</span>
                        <ArrowRight
                          className="h-4 w-4 transition-transform duration-200 [@media(hover:hover)]:group-hover:translate-x-1 motion-reduce:transition-none"
                          aria-hidden="true"
                        />
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
