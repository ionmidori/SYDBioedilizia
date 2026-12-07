'use client';

import { useCallback, useEffect, useRef, useState, type ReactElement } from 'react';
import { ArrowRight } from 'lucide-react';
import { DatumConnector } from '@/components/home/DatumConnector';
import { useMediaQuery } from '@/hooks/use-media-query';
import { openChat } from '@/lib/chat-events';
import {
  SYD_SEQUENCE_MANIFEST,
  getActiveSequenceBeat,
  getSequenceFrameUrl,
  type SequenceVariant,
} from '@/lib/editorial/home-media';
import { cn } from '@/lib/utils';

const MOBILE_DAMPING_LAMBDA = 8.5;
const DESKTOP_DAMPING_LAMBDA = 11;
const SNAP_EPSILON = 0.015;
const REDRAW_EPSILON = 0.02;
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
  alpha: number,
  clearFirst: boolean,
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

  if (clearFirst) {
    ctx.clearRect(0, 0, canvasWidth, canvasHeight);
  }
  ctx.globalAlpha = alpha;
  ctx.drawImage(img, sx, sy, sw, sh, 0, 0, canvasWidth, canvasHeight);
  if (alpha !== 1) {
    ctx.globalAlpha = 1;
  }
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

/**
 * Pure full-bleed scroll-scrubbed architectural transformation sequence.
 * Driven by native `position: sticky`, a passive scroll listener, and an
 * idle-stopping `requestAnimationFrame` smoothing loop (zero GSAP, zero Three.js).
 * Editorial typography appears suddenly with a "Tratto di Matita" hairline only
 * inside the two approved scroll beat windows, leaving entry, mid-transition,
 * and exit 100% unobstructed.
 */
export function ScrollSequenceCanvas(): ReactElement {
  const runwayRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  const [variant, setVariant] = useState<SequenceVariant>('desktop');
  const [activeBeat, setActiveBeat] = useState<0 | 1 | null>(null);
  const [shouldLoadFrames, setShouldLoadFrames] = useState(false);

  const framesRef = useRef<(HTMLImageElement | null)[]>([]);
  const targetFrameRef = useRef(0);
  const currentFrameRef = useRef(0);
  const lastDrawnFrameRef = useRef(-1);
  const lastTickTimeRef = useRef<number | null>(null);
  const rafIdRef = useRef<number | null>(null);

  // Sync desktop/mobile media query
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;

    const desktopQuery = window.matchMedia('(min-width: 1024px)');

    const updateVariant = () => setVariant(desktopQuery.matches ? 'desktop' : 'mobile');

    updateVariant();

    desktopQuery.addEventListener?.('change', updateVariant);

    return () => {
      desktopQuery.removeEventListener?.('change', updateVariant);
    };
  }, []);

  const drawNearestLoadedFrame = useCallback((framePosition: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const frames = framesRef.current;
    if (frames.length === 0) return;

    const clampedPos = clamp(framePosition, 0, frames.length - 1);
    const floorIdx = Math.floor(clampedPos);
    const ceilIdx = Math.min(frames.length - 1, Math.ceil(clampedPos));
    const frac = clampedPos - floorIdx;

    const baseImg = findNearestLoaded(frames, floorIdx);
    if (!baseImg) return;

    drawCoverImage(ctx, baseImg, canvas.width, canvas.height, 1, true);

    // Sub-frame crossfade eliminates discrete frame stepping on slow mobile thumb drags
    if (frac > 0.02 && ceilIdx !== floorIdx) {
      const nextImg = frames[ceilIdx];
      if (nextImg && nextImg.complete && nextImg.naturalWidth > 0 && nextImg !== baseImg) {
        drawCoverImage(ctx, nextImg, canvas.width, canvas.height, frac, false);
      }
    }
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
    if (reducedMotion) return;
    if (typeof window === 'undefined') return;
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
  }, [reducedMotion]);

  // Preload WebP sequence frames: frame 0 + last first, then batched remainder
  useEffect(() => {
    if (reducedMotion || !shouldLoadFrames) return;
    if (typeof window === 'undefined') return;

    const spec = SYD_SEQUENCE_MANIFEST[variant];
    const total = spec.frameCount;
    const images: (HTMLImageElement | null)[] = Array.from({ length: total }, () => null);
    framesRef.current = images;
    lastDrawnFrameRef.current = -1;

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
              if (isNearest || distance <= 1) {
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
      const inner = Array.from({ length: total - 2 }, (_, i) => i + 1);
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
  }, [drawNearestLoadedFrame, reducedMotion, shouldLoadFrames, variant]);

  // Passive scroll listener + idle-stopping rAF exponential smoothing loop
  useEffect(() => {
    if (reducedMotion) return;
    if (typeof window === 'undefined') return;
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;

    const frameCount = SYD_SEQUENCE_MANIFEST[variant].frameCount;
    const dampingLambda = variant === 'mobile' ? MOBILE_DAMPING_LAMBDA : DESKTOP_DAMPING_LAMBDA;

    const tick = (now: number) => {
      if (document.hidden) {
        rafIdRef.current = null;
        lastTickTimeRef.current = null;
        return;
      }

      const prevTime = lastTickTimeRef.current ?? now;
      lastTickTimeRef.current = now;
      const dt = Math.min(0.05, Math.max(0.001, (now - prevTime) / 1000));

      const target = targetFrameRef.current;
      const current = currentFrameRef.current;
      const delta = target - current;

      if (Math.abs(delta) < SNAP_EPSILON) {
        currentFrameRef.current = target;
        if (Math.abs(target - lastDrawnFrameRef.current) >= 0.001) {
          lastDrawnFrameRef.current = target;
          drawNearestLoadedFrame(target);
        }
        rafIdRef.current = null;
        lastTickTimeRef.current = null;
        return;
      }

      // Frame-rate-independent exponential damping (consistent across 60Hz & 120Hz mobile screens)
      const alpha = 1 - Math.exp(-dampingLambda * dt);
      const next = current + delta * alpha;
      currentFrameRef.current = next;

      if (Math.abs(next - lastDrawnFrameRef.current) >= REDRAW_EPSILON) {
        lastDrawnFrameRef.current = next;
        drawNearestLoadedFrame(next);
      }

      rafIdRef.current = window.requestAnimationFrame(tick);
    };

    const scheduleTick = () => {
      if (rafIdRef.current === null) {
        lastTickTimeRef.current = null;
        rafIdRef.current = window.requestAnimationFrame(tick);
      }
    };

    const handleScroll = () => {
      const runway = runwayRef.current;
      if (!runway) return;

      const rect = runway.getBoundingClientRect();
      const scrollable = Math.max(1, rect.height - window.innerHeight);
      const progress = clamp(-rect.top / scrollable, 0, 1);

      // The desktop flight moves fast: resting between two frames would show a double image
      const position = progress * (frameCount - 1);
      targetFrameRef.current = variant === 'desktop' ? Math.round(position) : position;
      scheduleTick();

      const nextBeat = getActiveSequenceBeat(variant, progress);
      setActiveBeat((prev) => (prev === nextBeat ? prev : nextBeat));
    };

    const handleVisibilityChange = () => {
      if (!document.hidden) {
        handleScroll();
      }
    };

    resizeCanvas();
    handleScroll();

    window.addEventListener('scroll', handleScroll, { passive: true });
    window.addEventListener('resize', resizeCanvas, { passive: true });
    document.addEventListener('visibilitychange', handleVisibilityChange);

    return () => {
      window.removeEventListener('scroll', handleScroll);
      window.removeEventListener('resize', resizeCanvas);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      if (rafIdRef.current !== null) {
        window.cancelAnimationFrame(rafIdRef.current);
        rafIdRef.current = null;
      }
      lastTickTimeRef.current = null;
    };
  }, [drawNearestLoadedFrame, reducedMotion, resizeCanvas, variant]);

  if (reducedMotion) {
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
          <div className="grid grid-cols-1 gap-10 md:grid-cols-2 md:gap-12">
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

  const hasActiveBeat = activeBeat !== null;

  return (
    <section
      aria-label="Dal rilievo al progetto finito"
      className="relative w-full bg-shade"
    >
      <div
        ref={runwayRef}
        data-sequence-runway
        className="relative w-full min-h-[260svh] md:min-h-[300svh] lg:min-h-[520svh] motion-reduce:min-h-0"
      >
        <div
          data-full-bleed="true"
          className="sticky top-0 h-[100svh] lg:h-[100dvh] w-full overflow-clip bg-shade"
        >
          {/* First frame as poster: the stage is never blank while the sequence loads */}
          <picture>
            <source media="(min-width: 1024px)" srcSet={getSequenceFrameUrl('desktop', 0)} />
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
              'pointer-events-none absolute inset-x-0 bottom-0 h-[65%] bg-gradient-to-t from-shade/90 via-shade/70 to-transparent transition-opacity duration-[240ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
              hasActiveBeat ? 'opacity-100' : 'opacity-0',
            )}
          />

          {/* Unboxed borderless editorial typography revealed at exact scroll thresholds */}
          <div
            data-sequence-overlay
            className="pointer-events-none absolute inset-x-0 bottom-0 z-10 pb-[calc(2rem+env(safe-area-inset-bottom))] md:pb-14 pr-16 md:pr-0"
          >
            <div className="container mx-auto px-4 md:px-6">
              <div className="relative max-w-xl min-h-[180px] sm:min-h-[200px]">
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
                      <div className="mb-3 flex items-center gap-3">
                        <DatumConnector
                          variant="pencil"
                          tone="on-scrim"
                          active={isActive}
                        />
                        <span className="text-xs font-medium uppercase tracking-[0.14em] text-on-scrim">
                          {beat.eyebrow}
                        </span>
                      </div>

                      <h2 className="font-serif text-3xl sm:text-4xl lg:text-5xl font-normal tracking-[-0.02em] leading-[1.1] text-on-scrim text-balance">
                        {beat.title}
                      </h2>

                      <p className="mt-3 max-w-md font-sans text-sm sm:text-base font-light leading-relaxed text-on-scrim">
                        {beat.subtitle}
                      </p>

                      <button
                        type="button"
                        tabIndex={isActive ? 0 : -1}
                        disabled={!isActive}
                        onClick={() => openChat(beat.chatPrompt)}
                        className="group mt-5 inline-flex min-h-11 items-center gap-2 text-sm font-medium text-on-scrim underline-offset-8 decoration-on-scrim transition-opacity [@media(hover:hover)]:hover:underline cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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
