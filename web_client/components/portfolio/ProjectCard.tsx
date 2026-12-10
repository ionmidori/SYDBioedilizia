"use client";

import { useId } from "react";
import { Plus } from "lucide-react";
import { cn } from "@/lib/utils";
import { triggerHaptic } from "@/lib/haptics";
import {
  EXAMPLE_LABEL,
  cardAccessibleName,
  type PortfolioCard,
} from "@/lib/portfolio";
import { ProjectImage } from "./ProjectImage";

/**
 * A card of the homepage gallery (mobile rail, tablet grid and desktop row alike).
 *
 * The photo is the whole card: no scrim, no dimming, no title/place/stats over it.
 * The only text is the project's description, collapsed by default and opened with
 * a click/tap on the card. It sits on a solid panel instead of a gradient, so it is
 * legible on any photo without washing the photo out.
 *
 * Nothing here animates `opacity`: the panel is revealed with a height transition
 * (grid-rows 0fr↔1fr, CLS-safe), and `visibility` keeps the collapsed text out of
 * the accessibility tree.
 */
export function ProjectCard({
  project,
  isOpen,
  onToggle,
  sizes,
  eager = false,
  className,
}: {
  project: PortfolioCard;
  isOpen: boolean;
  onToggle: () => void;
  /** `sizes` hint for next/image, matching the width the parent gives the card. */
  sizes: string;
  /** The first photos sit in the hero, above the fold (and are the LCP). */
  eager?: boolean;
  /** Sizing from the layout (aspect ratio, width, snap alignment). */
  className?: string;
}) {
  const descriptionId = useId();

  const handleToggle = () => {
    triggerHaptic();
    onToggle();
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (event.key === "Escape" && isOpen) {
      event.stopPropagation();
      onToggle();
    }
  };

  return (
    // The wrapper takes the layout's sizing; the button fills it. The "Esempio"
    // badge sits outside the button so the button's visible text ("Descrizione" /
    // "Chiudi") stays inside its accessible name (WCAG 2.5.3, label in name).
    <div className={cn("relative", className)}>
      <button
        type="button"
        onClick={handleToggle}
        onKeyDown={handleKeyDown}
        aria-expanded={isOpen}
        // An explicit name: computed from content it would repeat the photo's alt
        // text and, once open, read the whole description as part of the name.
        // "Mostra"/"Chiudi" match the visible "Descrizione"/"Chiudi".
        aria-label={`${cardAccessibleName(project)}. ${isOpen ? "Chiudi" : "Mostra"} la descrizione.`}
        // Only while it is shown: a hidden description must not be announced.
        aria-describedby={isOpen ? descriptionId : undefined}
        className={cn(
          "group relative block h-full w-full overflow-hidden rounded-none border border-line bg-surface-muted text-left shadow-none cursor-pointer touch-manipulation select-none",
          // No `cinematic-focus`: its focus-within scale(1.02) is only neutralised
          // inside a SnapRail item, so on the desktop row (overflow-x: auto clips
          // vertically too) a clicked card would grow and be cropped.
          "transition-colors duration-300 [@media(hover:hover)]:hover:border-line-strong",
          "focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas",
        )}
      >
        <ProjectImage
          project={project}
          sizes={sizes}
          eager={eager}
          className="object-cover transition-transform duration-700 ease-[cubic-bezier(0.22,1,0.36,1)] [@media(hover:hover)]:group-hover:scale-[1.03] motion-reduce:transition-none motion-reduce:group-hover:scale-100"
        />

        <span
          className={cn(
            "absolute inset-x-0 bottom-0 z-10 flex flex-col items-end",
            isOpen && "bg-canvas",
          )}
        >
          <span
            className={cn(
              "grid w-full transition-[grid-template-rows,visibility] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none",
              isOpen ? "visible grid-rows-[1fr]" : "invisible grid-rows-[0fr]",
            )}
          >
            <span className="block overflow-hidden">
              <span className="block rounded-none border-t border-line bg-canvas px-5 pt-4 pb-3">
                <span
                  aria-hidden="true"
                  className="mb-2.5 block h-px w-8 bg-accent"
                />
                {/* line-clamp on its own element: with padding on the same
                                one, a clamped line would peek through the padding. */}
                <span
                  id={descriptionId}
                  className="line-clamp-6 block font-sans text-sm font-light leading-relaxed text-ink"
                >
                  {project.description}
                </span>
              </span>
            </span>
          </span>

          {/* Visual affordance only — the whole card is the button. */}
          <span
            aria-hidden="true"
            className={cn(
              "inline-flex h-11 items-center gap-2 rounded-none border-t border-l px-4 font-sans text-xs font-medium uppercase tracking-[0.1em] transition-colors duration-200",
              isOpen
                ? "border-primary bg-primary text-on-primary"
                : "border-line bg-canvas text-ink [@media(hover:hover)]:group-hover:border-line-strong [@media(hover:hover)]:group-hover:text-primary-ink",
            )}
          >
            {isOpen ? "Chiudi" : "Descrizione"}
            <Plus
              strokeWidth={1.5}
              className={cn(
                "h-3.5 w-3.5 transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none",
                isOpen && "rotate-45",
              )}
            />
          </span>
        </span>
      </button>

      {/* Always visible, not only on open: an example must never pass for our work.
                Hidden from assistive tech: the button's name already starts with "Esempio:".
                `pointer-events-none`: a tap on it still opens the card. Inset by the
                button's 1px border, as when it was inside the button. */}
      {project.isExample && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute left-px top-px z-10 inline-flex items-center rounded-none border-b border-r border-line bg-canvas px-3 py-1.5 font-sans text-[11px] font-medium uppercase tracking-[0.12em] text-ink-muted"
        >
          {EXAMPLE_LABEL}
        </span>
      )}
    </div>
  );
}
