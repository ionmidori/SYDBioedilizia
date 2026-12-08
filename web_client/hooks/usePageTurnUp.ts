import { useEffect, useEffectEvent, type RefObject } from 'react';
import { animate, type AnimationPlaybackControls } from 'framer-motion';
import { M3EasingFM } from '@/lib/m3-motion';

/** Set on <html> during the turn: base.css blocks the visitor's scroll while it is there. */
const PAGE_TURN_ATTRIBUTE = 'data-page-turn';
const PAGE_TURN = { duration: 0.7, ease: M3EasingFM.standard } as const;
/** The visitor is "in the next section" once it covers this share of the screen. */
const NEXT_SECTION_SHARE = 0.5;
/** Scroll past the whole last frame, as a share of the screen, that turns the page. */
const TURN_AFTER_SHARE = 0.08;

interface PageTurnUpOptions {
  /** Tall element that gives the scroll-scrubbed scene its length. */
  runwayRef: RefObject<HTMLElement | null>;
  /** Sticky, full-screen picture inside the runway. */
  stageRef: RefObject<HTMLElement | null>;
  /** True: the stage must stay on its last frame. False: it follows the scroll again. */
  onHoldChange: (held: boolean) => void;
}

/**
 * Going back up from the section after a scroll-scrubbed scene, turns the page to the top instead
 * of rewinding the scene. Going back from inside the scene is left to the native scroll.
 *
 * The stage fills the screen along the whole runway, so while it is held on the last frame the
 * runway's start and end look the same: the scroll moves from one to the other unseen, and only
 * the last screen, up to the hero, is animated.
 */
export function usePageTurnUp({ runwayRef, stageRef, onHoldChange }: PageTurnUpOptions): void {
  const notifyHold = useEffectEvent(onHoldChange);

  useEffect(() => {
    const root = document.documentElement;
    let held = false;
    let turn: AnimationPlaybackControls | null = null;
    let heldRunwayHeight = 0;

    const setHeld = (next: boolean) => {
      if (held === next) return;
      held = next;
      notifyHold(next);
    };

    const scrollToInstantly = (top: number) => window.scrollTo({ top, behavior: 'instant' });

    const endTurn = () => {
      turn?.stop();
      turn = null;
      root.removeAttribute(PAGE_TURN_ATTRIBUTE);
    };

    const startTurn = (runwayTop: number) => {
      // Blocking the overflow also stops the momentum of a swipe, which on iOS ignores scrollTo
      root.setAttribute(PAGE_TURN_ATTRIBUTE, '');
      scrollToInstantly(runwayTop);
      turn = animate(runwayTop, 0, {
        ...PAGE_TURN,
        onUpdate: scrollToInstantly,
        onComplete: () => {
          endTurn();
          setHeld(false);
        },
      });
    };

    const update = () => {
      const runway = runwayRef.current;
      const stage = stageRef.current;
      if (!runway || !stage || root.hasAttribute(PAGE_TURN_ATTRIBUTE)) return;

      const { top, bottom, height } = runway.getBoundingClientRect();
      const screen = window.innerHeight;
      if (bottom < screen * (1 - NEXT_SECTION_SHARE)) {
        heldRunwayHeight = height;
        setHeld(true);
      } else if (top > 0 || height !== heldRunwayHeight) {
        // Not a scroll back through the video: a jump straight to the hero (Home key, scrollbar), or a
        // rotation or window resize that made the runway longer under a visitor who did not move
        setHeld(false);
      } else if (held && bottom > stage.offsetHeight + screen * TURN_AFTER_SHARE) {
        startTurn(Math.ceil(window.scrollY + top));
      }
    };

    window.addEventListener('scroll', update, { passive: true });
    window.addEventListener('resize', update, { passive: true });
    return () => {
      window.removeEventListener('scroll', update);
      window.removeEventListener('resize', update);
      endTurn();
    };
  }, [runwayRef, stageRef]);
}
