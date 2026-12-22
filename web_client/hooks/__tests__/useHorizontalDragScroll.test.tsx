import React, { useEffect } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import {
    useHorizontalDragScroll,
    type HorizontalDragScrollOptions,
} from '../useHorizontalDragScroll';

interface MockLayout {
    scrollWidth: number;
    clientWidth: number;
    scrollLeft: number;
}

function attachMockLayout(el: HTMLElement, layout: MockLayout) {
    Object.defineProperty(el, 'scrollWidth', {
        configurable: true,
        get: () => layout.scrollWidth,
    });
    Object.defineProperty(el, 'clientWidth', {
        configurable: true,
        get: () => layout.clientWidth,
    });
    Object.defineProperty(el, 'scrollLeft', {
        configurable: true,
        get: () => layout.scrollLeft,
        set: (value: number) => {
            const maxScroll = Math.max(0, layout.scrollWidth - layout.clientWidth);
            layout.scrollLeft = Math.max(0, Math.min(maxScroll, value));
        },
    });
}

function createPointerEvent(
    type: 'pointerdown' | 'pointermove' | 'pointerup' | 'pointercancel',
    init: {
        pointerType?: string;
        pointerId?: number;
        button?: number;
        clientX?: number;
    } = {},
): Event {
    const event = new MouseEvent(type, {
        bubbles: true,
        cancelable: true,
        button: init.button ?? 0,
        clientX: init.clientX ?? 0,
    });
    Object.defineProperty(event, 'pointerType', {
        configurable: true,
        value: init.pointerType ?? 'mouse',
    });
    Object.defineProperty(event, 'pointerId', {
        configurable: true,
        value: init.pointerId ?? 1,
    });
    return event;
}

let resizeCallback: ResizeObserverCallback | null = null;
const originalResizeObserver = global.ResizeObserver;

interface HarnessProps extends HorizontalDragScrollOptions {
    mounted?: boolean;
    onChipClick?: jest.Mock;
    onRender?: () => void;
    stepTriggerRef?: React.MutableRefObject<((dir: 'left' | 'right', reduceMotion: boolean) => void) | null>;
}

function Harness({
    mounted = true,
    thresholdPx,
    contentKey,
    hidden,
    onChipClick,
    onRender,
    stepTriggerRef,
}: HarnessProps) {
    onRender?.();
    const {
        scrollRef,
        hasOverflow,
        canScrollLeft,
        canScrollRight,
        isDragging,
        scrollByStep,
        containerProps,
    } = useHorizontalDragScroll({ thresholdPx, contentKey, hidden });

    useEffect(() => {
        if (stepTriggerRef) {
            stepTriggerRef.current = scrollByStep;
        }
    }, [stepTriggerRef, scrollByStep]);

    if (!mounted) {
        return <div data-testid="placeholder" data-dragging={String(isDragging)} />;
    }

    return (
        <div
            ref={scrollRef}
            data-testid="track"
            data-overflow={String(hasOverflow)}
            data-can-left={String(canScrollLeft)}
            data-can-right={String(canScrollRight)}
            data-dragging={String(isDragging)}
            {...containerProps}
        >
            <button type="button" onClick={onChipClick}>
                Bagno
            </button>
        </div>
    );
}

beforeEach(() => {
    jest.clearAllMocks();
    resizeCallback = null;
    global.ResizeObserver = class MockResizeObserver {
        constructor(callback: ResizeObserverCallback) {
            resizeCallback = callback;
        }
        observe() {}
        unobserve() {}
        disconnect() {}
    } as unknown as typeof ResizeObserver;
});

afterEach(() => {
    global.ResizeObserver = originalResizeObserver;
    jest.useRealTimers();
});

describe('useHorizontalDragScroll', () => {
    it('reports no overflow when content fits and allows normal chip clicks', () => {
        const onChipClick = jest.fn();
        render(<Harness onChipClick={onChipClick} />);
        const track = screen.getByTestId('track');
        attachMockLayout(track, { scrollWidth: 250, clientWidth: 250, scrollLeft: 0 });
        act(() => {
            resizeCallback?.([], {} as ResizeObserver);
        });

        expect(track).toHaveAttribute('data-overflow', 'false');
        expect(track).toHaveAttribute('data-can-left', 'false');
        expect(track).toHaveAttribute('data-can-right', 'false');

        const button = screen.getByRole('button', { name: 'Bagno' });
        fireEvent(track, createPointerEvent('pointerdown', { clientX: 100 }));
        fireEvent(window, createPointerEvent('pointermove', { clientX: 50 }));
        fireEvent(window, createPointerEvent('pointerup', { clientX: 50 }));
        fireEvent.click(button);

        expect(track).toHaveAttribute('data-dragging', 'false');
        expect(onChipClick).toHaveBeenCalledTimes(1);
    });

    it('tracks overflow and scroll edges via ResizeObserver, scroll, contentKey, and hidden changes', async () => {
        const { rerender } = render(<Harness contentKey={2} hidden={false} />);
        const track = screen.getByTestId('track');
        const layout: MockLayout = { scrollWidth: 250, clientWidth: 250, scrollLeft: 0 };
        attachMockLayout(track, layout);
        act(() => {
            resizeCallback?.([], {} as ResizeObserver);
        });
        expect(track).toHaveAttribute('data-overflow', 'false');

        // Adding rooms grows scrollWidth without changing container clientWidth
        layout.scrollWidth = 600;
        rerender(<Harness contentKey={5} hidden={false} />);
        await waitFor(() => {
            expect(track).toHaveAttribute('data-overflow', 'true');
            expect(track).toHaveAttribute('data-can-left', 'false');
            expect(track).toHaveAttribute('data-can-right', 'true');
        });

        // Scroll to middle
        layout.scrollLeft = 100;
        fireEvent.scroll(track);
        expect(track).toHaveAttribute('data-can-left', 'true');
        expect(track).toHaveAttribute('data-can-right', 'true');

        // Scroll to right end
        layout.scrollLeft = 350;
        fireEvent.scroll(track);
        expect(track).toHaveAttribute('data-can-left', 'true');
        expect(track).toHaveAttribute('data-can-right', 'false');

        // Hiding and showing re-measures layout cleanly
        rerender(<Harness contentKey={5} hidden={true} />);
        layout.scrollLeft = 0;
        rerender(<Harness contentKey={5} hidden={false} />);
        await waitFor(() => {
            expect(track).toHaveAttribute('data-can-left', 'false');
            expect(track).toHaveAttribute('data-can-right', 'true');
        });
    });

    it('treats small mouse movements below threshold as normal clicks', () => {
        const onChipClick = jest.fn();
        render(<Harness onChipClick={onChipClick} />);
        const track = screen.getByTestId('track');
        const layout: MockLayout = { scrollWidth: 600, clientWidth: 250, scrollLeft: 40 };
        attachMockLayout(track, layout);
        act(() => {
            resizeCallback?.([], {} as ResizeObserver);
        });

        const button = screen.getByRole('button', { name: 'Bagno' });
        fireEvent(button, createPointerEvent('pointerdown', { clientX: 100 }));
        fireEvent(window, createPointerEvent('pointermove', { clientX: 97 }));
        fireEvent(window, createPointerEvent('pointerup', { clientX: 97 }));
        fireEvent.click(button);

        expect(layout.scrollLeft).toBe(40);
        expect(track).toHaveAttribute('data-dragging', 'false');
        expect(onChipClick).toHaveBeenCalledTimes(1);
    });

    it('tracks mouse drag 1:1 without per-move re-renders, disables snap-x during drag, and suppresses trailing click', () => {
        const onChipClick = jest.fn();
        let renderCount = 0;
        render(<Harness onChipClick={onChipClick} onRender={() => { renderCount += 1; }} />);
        const track = screen.getByTestId('track');
        const layout: MockLayout = { scrollWidth: 600, clientWidth: 250, scrollLeft: 40 };
        attachMockLayout(track, layout);
        act(() => {
            resizeCallback?.([], {} as ResizeObserver);
        });

        const button = screen.getByRole('button', { name: 'Bagno' });
        fireEvent(button, createPointerEvent('pointerdown', { clientX: 200 }));
        fireEvent(window, createPointerEvent('pointermove', { clientX: 150 }));

        expect(layout.scrollLeft).toBe(90);
        expect(track).toHaveAttribute('data-dragging', 'true');
        expect(track.style.scrollSnapType).toBe('none');

        const rendersAfterDragStart = renderCount;
        fireEvent(window, createPointerEvent('pointermove', { clientX: 130 }));
        fireEvent(window, createPointerEvent('pointermove', { clientX: 110 }));
        expect(layout.scrollLeft).toBe(130);
        expect(renderCount).toBe(rendersAfterDragStart);

        fireEvent(window, createPointerEvent('pointerup', { clientX: 110 }));
        expect(track).toHaveAttribute('data-dragging', 'false');
        expect(track.style.scrollSnapType).toBe('');

        // Immediate trailing click after drag must be suppressed
        fireEvent.click(button);
        expect(onChipClick).not.toHaveBeenCalled();

        // Subsequent normal click works immediately
        fireEvent.click(button);
        expect(onChipClick).toHaveBeenCalledTimes(1);
    });

    it('clears click suppression on the next tick if pointer is released outside without firing a trailing click', () => {
        jest.useFakeTimers();
        const onChipClick = jest.fn();
        render(<Harness onChipClick={onChipClick} />);
        const track = screen.getByTestId('track');
        attachMockLayout(track, { scrollWidth: 600, clientWidth: 250, scrollLeft: 0 });
        act(() => {
            resizeCallback?.([], {} as ResizeObserver);
        });

        const button = screen.getByRole('button', { name: 'Bagno' });
        fireEvent(button, createPointerEvent('pointerdown', { clientX: 200 }));
        fireEvent(window, createPointerEvent('pointermove', { clientX: 150 }));
        fireEvent(window, createPointerEvent('pointerup', { clientX: 150 }));

        // No trailing click fired (pointer released outside strip); advance timer
        act(() => {
            jest.runOnlyPendingTimers();
        });

        fireEvent.click(button);
        expect(onChipClick).toHaveBeenCalledTimes(1);
    });

    it.each([
        { label: 'touch pointer', pointerType: 'touch', button: 0 },
        { label: 'pen pointer', pointerType: 'pen', button: 0 },
        { label: 'secondary mouse button', pointerType: 'mouse', button: 2 },
    ])('ignores $label to preserve native scrolling and context menus', ({ pointerType, button }) => {
        render(<Harness />);
        const track = screen.getByTestId('track');
        const layout: MockLayout = { scrollWidth: 600, clientWidth: 250, scrollLeft: 20 };
        attachMockLayout(track, layout);
        act(() => {
            resizeCallback?.([], {} as ResizeObserver);
        });

        fireEvent(track, createPointerEvent('pointerdown', { pointerType, button, clientX: 200 }));
        fireEvent(window, createPointerEvent('pointermove', { pointerType, button, clientX: 100 }));
        fireEvent(window, createPointerEvent('pointerup', { pointerType, button, clientX: 100 }));

        expect(layout.scrollLeft).toBe(20);
        expect(track).toHaveAttribute('data-dragging', 'false');
    });

    it('translates vertical mouse wheel to horizontal scroll when overflowing and respects ctrlKey/trackpad guards', () => {
        render(<Harness />);
        const track = screen.getByTestId('track');
        const layout: MockLayout = { scrollWidth: 600, clientWidth: 250, scrollLeft: 0 };
        attachMockLayout(track, layout);
        act(() => {
            resizeCallback?.([], {} as ResizeObserver);
        });

        // Standard pixel wheel
        const pixelWheel = new WheelEvent('wheel', { deltaY: 60, deltaX: 0, bubbles: true, cancelable: true });
        fireEvent(track, pixelWheel);
        expect(pixelWheel.defaultPrevented).toBe(true);
        expect(layout.scrollLeft).toBe(60);

        // Firefox line-mode wheel (deltaMode = 1)
        const lineWheel = new WheelEvent('wheel', { deltaY: 3, deltaX: 0, deltaMode: 1, bubbles: true, cancelable: true });
        fireEvent(track, lineWheel);
        expect(lineWheel.defaultPrevented).toBe(true);
        expect(layout.scrollLeft).toBe(108);

        // Ctrl+wheel (pinch zoom) must not be intercepted
        const zoomWheel = new WheelEvent('wheel', { deltaY: 40, ctrlKey: true, bubbles: true, cancelable: true });
        fireEvent(track, zoomWheel);
        expect(zoomWheel.defaultPrevented).toBe(false);
        expect(layout.scrollLeft).toBe(108);

        // Dominant horizontal trackpad swipe must pass through natively
        const horizontalWheel = new WheelEvent('wheel', { deltaX: 50, deltaY: 10, bubbles: true, cancelable: true });
        fireEvent(track, horizontalWheel);
        expect(horizontalWheel.defaultPrevented).toBe(false);
        expect(layout.scrollLeft).toBe(108);

        // No overflow: vertical wheel passes through to page
        layout.scrollWidth = 250;
        const noOverflowWheel = new WheelEvent('wheel', { deltaY: 50, bubbles: true, cancelable: true });
        fireEvent(track, noOverflowWheel);
        expect(noOverflowWheel.defaultPrevented).toBe(false);
    });

    it('supports programmatic scrollByStep respecting reduced motion', () => {
        const stepTriggerRef = { current: null as ((dir: 'left' | 'right', reduceMotion: boolean) => void) | null };
        render(<Harness stepTriggerRef={stepTriggerRef} />);
        const track = screen.getByTestId('track');
        attachMockLayout(track, { scrollWidth: 600, clientWidth: 300, scrollLeft: 0 });
        const scrollByMock = jest.fn();
        track.scrollBy = scrollByMock;

        act(() => {
            stepTriggerRef.current?.('right', false);
        });
        expect(scrollByMock).toHaveBeenCalledWith({ left: 210, behavior: 'smooth' });

        act(() => {
            stepTriggerRef.current?.('left', true);
        });
        expect(scrollByMock).toHaveBeenCalledWith({ left: -210, behavior: 'auto' });
    });

    it('cleans up active window drag listeners on unmount mid-drag', () => {
        const { unmount } = render(<Harness />);
        const track = screen.getByTestId('track');
        const layout: MockLayout = { scrollWidth: 600, clientWidth: 250, scrollLeft: 10 };
        attachMockLayout(track, layout);
        act(() => {
            resizeCallback?.([], {} as ResizeObserver);
        });

        fireEvent(track, createPointerEvent('pointerdown', { clientX: 200 }));
        fireEvent(window, createPointerEvent('pointermove', { clientX: 160 }));
        expect(layout.scrollLeft).toBe(50);

        unmount();

        // Subsequent window pointer events must be no-ops
        fireEvent(window, createPointerEvent('pointermove', { clientX: 100 }));
        fireEvent(window, createPointerEvent('pointerup', { clientX: 100 }));
        expect(layout.scrollLeft).toBe(50);
    });

    it('resets isDragging to false when only the scroll element unmounts and remounts mid-drag', () => {
        const { rerender } = render(<Harness mounted={true} />);
        const track = screen.getByTestId('track');
        attachMockLayout(track, { scrollWidth: 600, clientWidth: 250, scrollLeft: 0 });
        act(() => {
            resizeCallback?.([], {} as ResizeObserver);
        });

        fireEvent(track, createPointerEvent('pointerdown', { clientX: 200 }));
        fireEvent(window, createPointerEvent('pointermove', { clientX: 140 }));
        expect(track).toHaveAttribute('data-dragging', 'true');

        // Strip collapses (e.g. Escape pressed mid-drag) while parent host stays mounted
        rerender(<Harness mounted={false} />);
        expect(screen.getByTestId('placeholder')).toHaveAttribute('data-dragging', 'false');

        // Re-expanding the strip must mount cleanly with isDragging === false
        rerender(<Harness mounted={true} />);
        expect(screen.getByTestId('track')).toHaveAttribute('data-dragging', 'false');
    });

    it.each(['blur', 'lostpointercapture'] as const)(
        'ends active drag and restores scrollSnapType on %s',
        (interruptEvent) => {
            render(<Harness />);
            const track = screen.getByTestId('track');
            const layout: MockLayout = { scrollWidth: 600, clientWidth: 250, scrollLeft: 20 };
            attachMockLayout(track, layout);
            act(() => {
                resizeCallback?.([], {} as ResizeObserver);
            });

            fireEvent(track, createPointerEvent('pointerdown', { clientX: 200 }));
            fireEvent(window, createPointerEvent('pointermove', { clientX: 150 }));
            expect(track).toHaveAttribute('data-dragging', 'true');
            expect(track.style.scrollSnapType).toBe('none');
            expect(layout.scrollLeft).toBe(70);

            if (interruptEvent === 'blur') {
                fireEvent(window, new Event('blur'));
            } else {
                fireEvent(track, createPointerEvent('pointercancel', { pointerId: 1 }));
                // Re-start drag to test lostpointercapture directly
                fireEvent(track, createPointerEvent('pointerdown', { clientX: 200 }));
                fireEvent(window, createPointerEvent('pointermove', { clientX: 150 }));
                expect(track).toHaveAttribute('data-dragging', 'true');
                fireEvent(track, new Event('lostpointercapture'));
            }

            expect(track).toHaveAttribute('data-dragging', 'false');
            expect(track.style.scrollSnapType).toBe('');

            // Moving pointer after interruption must not keep scrolling the strip
            const scrollAfterInterrupt = layout.scrollLeft;
            fireEvent(window, createPointerEvent('pointermove', { clientX: 80 }));
            expect(layout.scrollLeft).toBe(scrollAfterInterrupt);
        },
    );
});
