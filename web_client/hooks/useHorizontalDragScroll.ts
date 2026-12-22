'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent, type MouseEvent, type PointerEvent as ReactPointerEvent } from 'react';

/** Minimum horizontal pointer travel (px) before a mouse press becomes a drag gesture. */
const DEFAULT_DRAG_THRESHOLD_PX = 6;
/** Subpixel tolerance (px) to avoid false overflow/edge-fade triggers under fractional DPR zoom. */
const OVERFLOW_EPSILON_PX = 1;
/** Approximate CSS pixel height per line when Firefox dispatches `WheelEvent.DOM_DELTA_LINE`. */
const WHEEL_LINE_HEIGHT_PX = 16;
/** Minimum distance (px) scrolled by `scrollByStep`. */
const MIN_SCROLL_STEP_PX = 120;
/** Fraction of the visible track width scrolled by `scrollByStep`. */
const SCROLL_STEP_VIEWPORT_RATIO = 0.7;

interface OverflowState {
    hasOverflow: boolean;
    canScrollLeft: boolean;
    canScrollRight: boolean;
}

interface DragSession {
    active: boolean;
    pointerId: number;
    startX: number;
    startScrollLeft: number;
    hasDragged: boolean;
}

const INITIAL_OVERFLOW: OverflowState = {
    hasOverflow: false,
    canScrollLeft: false,
    canScrollRight: false,
};

const IDLE_DRAG_SESSION: DragSession = {
    active: false,
    pointerId: -1,
    startX: 0,
    startScrollLeft: 0,
    hasDragged: false,
};

function computeOverflowState(el: HTMLDivElement): OverflowState {
    const maxScroll = Math.max(0, el.scrollWidth - el.clientWidth);
    const hasOverflow = maxScroll > OVERFLOW_EPSILON_PX;
    return {
        hasOverflow,
        canScrollLeft: hasOverflow && el.scrollLeft > OVERFLOW_EPSILON_PX,
        canScrollRight: hasOverflow && el.scrollLeft < maxScroll - OVERFLOW_EPSILON_PX,
    };
}

function normalizeWheelDeltaY(event: WheelEvent, clientWidth: number): number {
    if (event.deltaMode === 1) return event.deltaY * WHEEL_LINE_HEIGHT_PX;
    if (event.deltaMode === 2) return event.deltaY * Math.max(clientWidth, MIN_SCROLL_STEP_PX);
    return event.deltaY;
}

export interface HorizontalDragScrollOptions {
    /** Drag activation threshold in CSS pixels (default: 6). */
    thresholdPx?: number;
    /** Value whose change triggers overflow re-measurement (e.g. number of chips). */
    contentKey?: number | string;
    /** Whether the scroll container is currently hidden via `display: none`. */
    hidden?: boolean;
}

export interface HorizontalDragScrollResult {
    /** Callback ref for the horizontal scroll container (handles conditional mounting cleanly). */
    scrollRef: (node: HTMLDivElement | null) => void;
    /** True when content overflows horizontally (`scrollWidth > clientWidth + 1`). */
    hasOverflow: boolean;
    /** True when the track is scrolled past the left edge. */
    canScrollLeft: boolean;
    /** True when more content exists beyond the right edge. */
    canScrollRight: boolean;
    /** True only while a mouse drag past `thresholdPx` is active (never updates per move frame). */
    isDragging: boolean;
    /** Programmatically scrolls horizontally by one viewport step, honoring reduced motion. */
    scrollByStep: (direction: 'left' | 'right', reduceMotion: boolean) => void;
    /** Event handlers to spread onto the horizontal scroll container. */
    containerProps: {
        onPointerDown: (e: ReactPointerEvent<HTMLDivElement>) => void;
        onClickCapture: (e: MouseEvent<HTMLDivElement>) => void;
        onDragStart: (e: DragEvent<HTMLDivElement>) => void;
    };
}

/**
 * Mouse-only click-and-drag + vertical-to-horizontal wheel scrolling for compact horizontal rails.
 *
 * Design invariants:
 * - Touch and pen pointers are never intercepted, preserving native iOS/Android momentum scroll.
 * - Track phase writes `scrollLeft` 1:1 from a mutable ref with zero React re-renders per move.
 * - `scroll-snap-type` is temporarily disabled only while actively dragging and restored on release.
 * - Normal clicks below `thresholdPx` fire unimpeded; trailing clicks after a real drag are
 *   suppressed in `onClickCapture`, with a next-tick reset if released outside the track.
 */
export function useHorizontalDragScroll({
    thresholdPx = DEFAULT_DRAG_THRESHOLD_PX,
    contentKey,
    hidden = false,
}: HorizontalDragScrollOptions = {}): HorizontalDragScrollResult {
    const [scrollEl, setScrollEl] = useState<HTMLDivElement | null>(null);
    const scrollElRef = useRef<HTMLDivElement | null>(null);
    const [overflow, setOverflow] = useState<OverflowState>(INITIAL_OVERFLOW);
    const [isDragging, setIsDragging] = useState(false);

    const dragRef = useRef<DragSession>({ ...IDLE_DRAG_SESSION });
    const suppressNextClickRef = useRef(false);
    const suppressResetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const detachWindowListenersRef = useRef<(() => void) | null>(null);

    const clearSuppressTimer = useCallback(() => {
        if (suppressResetTimerRef.current !== null) {
            clearTimeout(suppressResetTimerRef.current);
            suppressResetTimerRef.current = null;
        }
    }, []);

    const updateOverflow = useCallback((el: HTMLDivElement | null) => {
        if (!el) {
            setOverflow((prev) =>
                !prev.hasOverflow && !prev.canScrollLeft && !prev.canScrollRight ? prev : INITIAL_OVERFLOW,
            );
            return;
        }
        const next = computeOverflowState(el);
        setOverflow((prev) =>
            prev.hasOverflow === next.hasOverflow &&
            prev.canScrollLeft === next.canScrollLeft &&
            prev.canScrollRight === next.canScrollRight
                ? prev
                : next,
        );
    }, []);

    const scrollRef = useCallback(
        (node: HTMLDivElement | null) => {
            scrollElRef.current = node;
            setScrollEl(node);
            updateOverflow(node);
            if (!node) {
                setIsDragging((prev) => (prev ? false : prev));
            }
        },
        [updateOverflow],
    );

    // Observe container resize, scroll position, and non-passive wheel events.
    useEffect(() => {
        if (!scrollEl) return;

        const handleMeasure = () => updateOverflow(scrollEl);
        const rafId = requestAnimationFrame(handleMeasure);

        let observer: ResizeObserver | null = null;
        if (typeof ResizeObserver !== 'undefined') {
            observer = new ResizeObserver(handleMeasure);
            observer.observe(scrollEl);
        }

        const handleWheel = (event: WheelEvent) => {
            if (event.ctrlKey) return;
            if (scrollEl.scrollWidth <= scrollEl.clientWidth + OVERFLOW_EPSILON_PX) return;
            if (event.deltaY === 0 || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;

            event.preventDefault();
            scrollEl.scrollLeft += normalizeWheelDeltaY(event, scrollEl.clientWidth);
            handleMeasure();
        };

        scrollEl.addEventListener('scroll', handleMeasure, { passive: true });
        scrollEl.addEventListener('wheel', handleWheel, { passive: false });

        return () => {
            cancelAnimationFrame(rafId);
            observer?.disconnect();
            scrollEl.removeEventListener('scroll', handleMeasure);
            scrollEl.removeEventListener('wheel', handleWheel);
        };
    }, [scrollEl, updateOverflow, contentKey, hidden]);

    // Ensure any active drag session or timer is torn down cleanly on unmount or element swap.
    useEffect(() => {
        return () => {
            detachWindowListenersRef.current?.();
            detachWindowListenersRef.current = null;
            clearSuppressTimer();
            suppressNextClickRef.current = false;
            dragRef.current = { ...IDLE_DRAG_SESSION };
            if (scrollEl) {
                scrollEl.style.scrollSnapType = '';
            }
        };
    }, [scrollEl, clearSuppressTimer]);

    const onPointerDown = useCallback(
        (event: ReactPointerEvent<HTMLDivElement>) => {
            // Mouse primary button only (excluding macOS Ctrl+Click) — never intercept touch or pen scrolling.
            if (event.pointerType !== 'mouse' || event.button !== 0 || event.ctrlKey) return;

            const el = scrollElRef.current;
            if (!el || el.scrollWidth <= el.clientWidth + OVERFLOW_EPSILON_PX) return;

            detachWindowListenersRef.current?.();
            clearSuppressTimer();
            suppressNextClickRef.current = false;

            dragRef.current = {
                active: true,
                pointerId: event.pointerId,
                startX: event.clientX,
                startScrollLeft: el.scrollLeft,
                hasDragged: false,
            };

            const endDragSession = () => {
                const session = dragRef.current;
                if (!session.active) return;

                const didDrag = session.hasDragged;
                const { pointerId } = session;
                // Clear session state BEFORE releasePointerCapture so any synchronous
                // lostpointercapture event is an idempotent no-op.
                dragRef.current = { ...IDLE_DRAG_SESSION };
                detachWindowListenersRef.current?.();
                detachWindowListenersRef.current = null;

                if (didDrag) {
                    try {
                        if (el.hasPointerCapture?.(pointerId)) {
                            el.releasePointerCapture(pointerId);
                        }
                    } catch {
                        // Pointer capture may already have been released by the browser.
                    }
                    el.style.scrollSnapType = '';
                    setIsDragging(false);
                    updateOverflow(el);

                    // Reset suppression on next tick in case pointerup occurred outside the strip
                    // and the browser does not synthesize a trailing click inside it.
                    suppressResetTimerRef.current = setTimeout(() => {
                        suppressNextClickRef.current = false;
                        suppressResetTimerRef.current = null;
                    }, 0);
                }
            };

            const finishDrag = (endEvent: PointerEvent) => {
                if (endEvent.pointerId !== dragRef.current.pointerId) return;
                endDragSession();
            };

            const handlePointerMove = (moveEvent: PointerEvent) => {
                const session = dragRef.current;
                if (!session.active || moveEvent.pointerId !== session.pointerId) return;

                const deltaX = moveEvent.clientX - session.startX;
                if (!session.hasDragged) {
                    if (Math.abs(deltaX) < thresholdPx) return;
                    session.hasDragged = true;
                    suppressNextClickRef.current = true;
                    el.style.scrollSnapType = 'none';
                    setIsDragging(true);
                    try {
                        el.setPointerCapture?.(session.pointerId);
                    } catch {
                        // Ignore in environments without pointer capture support (e.g. jsdom).
                    }
                }

                // Track phase 1:1 — direct DOM mutation, zero per-frame React state updates.
                el.scrollLeft = session.startScrollLeft - deltaX;
            };

            window.addEventListener('pointermove', handlePointerMove);
            window.addEventListener('pointerup', finishDrag);
            window.addEventListener('pointercancel', finishDrag);
            window.addEventListener('blur', endDragSession);
            el.addEventListener('lostpointercapture', endDragSession);

            detachWindowListenersRef.current = () => {
                window.removeEventListener('pointermove', handlePointerMove);
                window.removeEventListener('pointerup', finishDrag);
                window.removeEventListener('pointercancel', finishDrag);
                window.removeEventListener('blur', endDragSession);
                el.removeEventListener('lostpointercapture', endDragSession);
            };
        },
        [thresholdPx, clearSuppressTimer, updateOverflow],
    );

    const onClickCapture = useCallback(
        (event: MouseEvent<HTMLDivElement>) => {
            if (!suppressNextClickRef.current) return;
            event.preventDefault();
            event.stopPropagation();
            suppressNextClickRef.current = false;
            clearSuppressTimer();
        },
        [clearSuppressTimer],
    );

    const onDragStart = useCallback((event: DragEvent<HTMLDivElement>) => {
        event.preventDefault();
    }, []);

    const scrollByStep = useCallback((direction: 'left' | 'right', reduceMotion: boolean) => {
        const el = scrollElRef.current;
        if (!el) return;
        const step = Math.max(MIN_SCROLL_STEP_PX, Math.round(el.clientWidth * SCROLL_STEP_VIEWPORT_RATIO));
        el.scrollBy?.({
            left: direction === 'right' ? step : -step,
            behavior: reduceMotion ? 'auto' : 'smooth',
        });
    }, []);

    const containerProps = useMemo(
        () => ({
            onPointerDown,
            onClickCapture,
            onDragStart,
        }),
        [onPointerDown, onClickCapture, onDragStart],
    );

    return {
        scrollRef,
        hasOverflow: overflow.hasOverflow,
        canScrollLeft: overflow.canScrollLeft,
        canScrollRight: overflow.canScrollRight,
        isDragging,
        scrollByStep,
        containerProps,
    };
}
