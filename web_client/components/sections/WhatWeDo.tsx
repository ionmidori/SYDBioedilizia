"use client";

import { useRef, useState, type ReactElement } from "react";
import {
  motion,
  useScroll,
  useSpring,
  useTransform,
  type MotionValue,
} from "framer-motion";
import { Plus } from "lucide-react";
import { useMediaQuery } from "@/hooks/use-media-query";
import { activities } from "@/lib/activities-data";
import { MATERIAL_BRIDGE_MEDIA } from "@/lib/editorial/home-media";
import { SCROLL_SPRING } from "@/lib/m3-motion";
import { cn } from "@/lib/utils";

interface WordTrack {
  readonly opacityInput: number[];
  readonly opacityOutput: number[];
  readonly yInput: number[];
  readonly yOutput: number[];
  readonly scaleInput: number[];
  readonly scaleOutput: number[];
}

/**
 * Choreographed rising scroll tracks (per `choreograph` + `scroll-scrubbed-visual-sequence`):
 * - Word 1 ("Materia") enters, glides slowly upward across the photograph with generous
 *   reading dwell, and fades out at the top just as Word 2 begins (slight handoff overlap).
 * - Word 2 ("Struttura") repeats the rising gesture with equal reading dwell.
 * - Word 3 ("Luce") arrives as the closing statement and settles cleanly in place.
 */
const WORD_TRACKS: readonly WordTrack[] = [
  {
    opacityInput: [0.03, 0.12, 0.27, 0.36],
    opacityOutput: [0, 1, 1, 0],
    yInput: [0.03, 0.14, 0.27, 0.36],
    yOutput: [48, 8, -42, -96],
    scaleInput: [0.03, 0.14, 0.36],
    scaleOutput: [0.97, 1, 0.98],
  },
  {
    opacityInput: [0.34, 0.43, 0.58, 0.67],
    opacityOutput: [0, 1, 1, 0],
    yInput: [0.34, 0.45, 0.58, 0.67],
    yOutput: [48, 8, -42, -96],
    scaleInput: [0.34, 0.45, 0.67],
    scaleOutput: [0.97, 1, 0.98],
  },
  {
    opacityInput: [0.65, 0.75, 0.92, 1.0],
    opacityOutput: [0, 1, 1, 1],
    yInput: [0.65, 0.77, 0.96],
    yOutput: [44, 0, -24],
    scaleInput: [0.65, 0.77],
    scaleOutput: [0.97, 1],
  },
];

function BridgeWord({
  word,
  track,
  progress,
  reduceMotion,
}: {
  word: string;
  track: WordTrack;
  progress: MotionValue<number>;
  reduceMotion: boolean;
}): ReactElement {
  const opacity = useTransform(
    progress,
    track.opacityInput,
    track.opacityOutput,
  );
  const y = useTransform(progress, track.yInput, track.yOutput);
  const scale = useTransform(progress, track.scaleInput, track.scaleOutput);

  if (reduceMotion) {
    return (
      <span className="block font-serif italic text-5xl sm:text-6xl lg:text-7xl font-normal tracking-[-0.025em] leading-[1.06] text-on-scrim">
        {word}
      </span>
    );
  }

  return (
    <motion.span
      style={{ opacity, y, scale }}
      className="absolute inset-x-0 font-serif italic text-5xl sm:text-6xl lg:text-7xl font-normal tracking-[-0.025em] leading-[1.06] text-on-scrim will-change-transform"
    >
      {word}
    </motion.span>
  );
}

function BridgePicture({
  alt,
  className,
}: {
  alt: string;
  className?: string;
}): ReactElement {
  return (
    <picture className="block h-full w-full">
      <source
        media="(min-width: 1024px)"
        srcSet={MATERIAL_BRIDGE_MEDIA.desktopUrl}
      />
      <img
        src={MATERIAL_BRIDGE_MEDIA.mobileUrl}
        alt={alt}
        width={MATERIAL_BRIDGE_MEDIA.mobileWidth}
        height={MATERIAL_BRIDGE_MEDIA.mobileHeight}
        loading="lazy"
        decoding="async"
        className={cn("block h-full w-full object-cover", className)}
      />
    </picture>
  );
}

/**
 * Full-bleed travertine & oak material transition where three white editorial
 * words rise and hand off sequentially on scroll over the photograph, leading
 * into the method accordion (01-06) over the same photograph turned upside down.
 */
export function WhatWeDo(): ReactElement {
  const [openId, setOpenId] = useState<string | null>(
    activities[0]?.id ?? null,
  );
  const bridgeRef = useRef<HTMLDivElement>(null);
  // Not framer's useReducedMotion(): it is already true while hydrating, so React would keep
  // the server's animated markup (words at opacity 0). This one hydrates as false, then updates.
  const reduceMotion = useMediaQuery("(prefers-reduced-motion: reduce)");
  const { scrollYProgress } = useScroll({
    target: bridgeRef,
    offset: ["start start", "end end"],
  });
  const smoothProgress = useSpring(scrollYProgress, SCROLL_SPRING);

  return (
    <section
      id="cosa-facciamo"
      aria-labelledby="cosa-facciamo-title"
      className="bg-canvas text-ink overflow-x-clip border-t border-line"
    >
      {/* Full-bleed straight-cut material bridge with rising solo-word scroll choreography */}
      <div
        ref={bridgeRef}
        data-material-bridge
        className={cn(
          "relative w-full bg-shade",
          reduceMotion
            ? "h-stage"
            : "min-h-[280svh] motion-reduce:min-h-0",
        )}
      >
        <div
          className={cn(
            "w-full overflow-clip bg-shade",
            reduceMotion ? "relative h-full" : "sticky top-0 h-stage",
          )}
        >
          <BridgePicture alt={MATERIAL_BRIDGE_MEDIA.alt} />

          {/* Subtle dark scrim ensuring crisp white typography over travertine & alabaster */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 bg-gradient-to-t from-shade/65 via-shade/35 to-shade/25"
          />

          <div className="pointer-events-none absolute inset-0 z-10 flex items-center">
            <div className="container mx-auto px-5 sm:px-8 md:px-6">
              <p
                className={cn(
                  reduceMotion
                    ? "flex flex-col gap-2 sm:gap-3 md:flex-row md:gap-x-6"
                    : "relative flex h-24 items-center",
                )}
              >
                {MATERIAL_BRIDGE_MEDIA.words.map((word, index) => (
                  <BridgeWord
                    key={word}
                    word={word}
                    track={
                      WORD_TRACKS[index] ?? WORD_TRACKS[WORD_TRACKS.length - 1]
                    }
                    progress={smoothProgress}
                    reduceMotion={reduceMotion}
                  />
                ))}
              </p>
            </div>
          </div>
        </div>
      </div>

      {/* Method accordion (01-06). Its backdrop is the bridge photograph upside down, at the same
          size and with the same scrim at the edge, so the two pictures join without a visible cut.
          It stays still behind the list, whatever height the open row gives to the section. */}
      <div
        data-method
        className="relative min-h-stage bg-shade text-on-scrim"
      >
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0"
        >
          <div className="sticky top-0 h-stage w-full overflow-clip">
            <BridgePicture alt="" className="-scale-y-100" />
            <div className="absolute inset-0 bg-gradient-to-b from-shade/65 via-shade/75 to-shade/75" />
          </div>
        </div>

        <div className="relative z-10 container mx-auto px-5 sm:px-8 md:px-6 py-24 md:py-32">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-14 items-start">
            <div className="lg:col-span-4 lg:sticky lg:top-28">
              <h2
                id="cosa-facciamo-title"
                className="font-serif text-3xl sm:text-4xl lg:text-5xl font-normal tracking-[-0.02em] leading-[1.12] text-on-scrim"
              >
                Come lavoriamo
              </h2>
              <p className="mt-4 font-sans text-base leading-relaxed text-on-scrim">
                Dalla singola lavorazione alla ristrutturazione integrale:
                squadre specializzate, materiali certificati e impianti a norma,
                con un unico referente dal sopralluogo alla consegna.
              </p>
            </div>

            <div className="lg:col-span-8">
              <ol className="border-y border-on-scrim/30 divide-y divide-on-scrim/30">
                {activities.map((activity, index) => {
                  const ordinal = String(index + 1).padStart(2, "0");
                  const isOpen = openId === activity.id;
                  const panelId = `what-we-do-panel-${activity.id}`;

                  return (
                    <li key={activity.id}>
                      <h3>
                        <button
                          type="button"
                          aria-expanded={isOpen}
                          aria-controls={panelId}
                          onClick={() =>
                            setOpenId((prev) =>
                              prev === activity.id ? null : activity.id,
                            )
                          }
                          className="group flex w-full items-center justify-between gap-4 py-5 md:py-6 min-h-14 text-left cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-on-scrim focus-visible:ring-offset-2 focus-visible:ring-offset-shade"
                        >
                          <span className="flex items-center gap-3.5 min-w-0">
                            <span className="font-sans text-xs font-medium tabular-nums tracking-[0.08em] text-on-scrim shrink-0">
                              {ordinal}
                            </span>
                            <span
                              aria-hidden="true"
                              className="hidden md:block h-px w-8 origin-left scale-x-0 bg-accent transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] [@media(hover:hover)]:group-hover:scale-x-100 motion-reduce:transition-none"
                            />
                            <span className="font-serif text-xl sm:text-2xl font-normal tracking-[-0.015em] text-on-scrim">
                              {activity.title}
                            </span>
                          </span>

                          <Plus
                            aria-hidden="true"
                            strokeWidth={1.5}
                            className={cn(
                              "h-5 w-5 shrink-0 text-on-scrim transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none",
                              isOpen && "rotate-45",
                            )}
                          />
                        </button>
                      </h3>

                      <div
                        id={panelId}
                        className={cn(
                          "grid transition-[grid-template-rows,visibility] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none",
                          isOpen
                            ? "visible grid-rows-[1fr]"
                            : "invisible grid-rows-[0fr]",
                        )}
                      >
                        <div className="overflow-hidden">
                          <p className="pb-6 pl-0 md:pl-8 max-w-2xl font-sans text-sm sm:text-base leading-relaxed text-on-scrim">
                            {activity.description}
                          </p>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ol>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
