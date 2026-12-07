import { render, screen, fireEvent, act } from '@testing-library/react';
import { SnapRail } from '@/components/ui/snap-rail';

type MockObserver = {
    callback: (entries: unknown[]) => void;
    options?: { root?: unknown };
    elements: Set<Element>;
};

function observers() {
    return (global as unknown as { __intersectionObservers: MockObserver[] }).__intersectionObservers;
}

/**
 * SnapRail mounts up to two IntersectionObservers: one rooted on the rail itself
 * (active-item tracking, always present) and one rooted on the viewport (auto-play
 * visibility, only when `autoPlay` is set). They must be told apart by `root`, not by
 * registration order — order flips depending on whether `autoPlay` is on.
 */
function findObserver(hasRoot: boolean): MockObserver {
    const list = observers();
    for (let i = list.length - 1; i >= 0; i--) {
        if (Boolean(list[i].options?.root) === hasRoot) return list[i];
    }
    throw new Error(`No IntersectionObserver with hasRoot=${hasRoot} was registered`);
}

/** Drives the active-item callback the way a real swipe would. */
function reportIntersection(entries: { index: number; ratio: number }[]) {
    const observer = findObserver(true);
    const elements = Array.from(observer.elements);

    act(() => {
        observer.callback(
            entries.map(({ index, ratio }) => ({
                target: elements[index],
                isIntersecting: ratio > 0,
                intersectionRatio: ratio,
            })),
        );
    });
}

/** Drives the auto-play visibility callback — whether the rail is on screen at all. */
function reportRailVisibility(isVisible: boolean) {
    const observer = findObserver(false);
    act(() => {
        observer.callback([{ isIntersecting: isVisible }]);
    });
}

beforeEach(() => {
    (global as unknown as { __intersectionObservers: unknown[] }).__intersectionObservers = [];
    jest.clearAllMocks();
    // The rail scrolls itself horizontally (scrollBy); jsdom has no element scrolling.
    Element.prototype.scrollBy = jest.fn();
    // `clearAllMocks` clears call history but not a `mockImplementation` a previous
    // test installed — without resetting it here, a reduced-motion override from one
    // test silently leaks into every test that runs after it in this file.
    (window.matchMedia as jest.Mock).mockImplementation((query: string) => ({
        matches: false,
        media: query,
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
    }));
});

describe('SnapRail', () => {
    it('exposes the rail as a labelled region', () => {
        render(
            <SnapRail ariaLabel="Progetti in evidenza">
                <div>Uno</div>
            </SnapRail>,
        );

        expect(screen.getByRole('region', { name: 'Progetti in evidenza' })).toBeInTheDocument();
    });

    it('applies the snap alignment matching the align prop', () => {
        const { container, rerender } = render(
            <SnapRail ariaLabel="Rail" align="center">
                <div>Uno</div>
            </SnapRail>,
        );
        expect(container.querySelector('[data-rail-item]')).toHaveClass('snap-center');

        rerender(
            <SnapRail ariaLabel="Rail" align="start">
                <div>Uno</div>
            </SnapRail>,
        );
        expect(container.querySelector('[data-rail-item]')).toHaveClass('snap-start');
    });

    it('pads a centered rail enough to actually center the resting card', () => {
        // A fixed inset shorter than (rail width - item width) / 2 leaves the card at
        // scrollLeft: 0 unable to reach center — this is the bug being guarded against.
        const { getByRole, rerender } = render(
            <SnapRail ariaLabel="Rail" align="center" itemWidth="85vw">
                <div>Uno</div>
            </SnapRail>,
        );
        expect(getByRole('region', { name: 'Rail' })).toHaveStyle({
            paddingInline: 'calc((100vw - 85vw) / 2)',
        });

        // A start-aligned rail is meant to sit flush against the edge — it must not
        // pick up the same padding.
        rerender(
            <SnapRail ariaLabel="Rail" align="start" itemWidth="85vw">
                <div>Uno</div>
            </SnapRail>,
        );
        expect(getByRole('region', { name: 'Rail' })).not.toHaveStyle({
            paddingInline: 'calc((100vw - 85vw) / 2)',
        });
    });

    it('reports the most visible item as active, not the last one seen', () => {
        const onActiveChange = jest.fn();
        render(
            <SnapRail ariaLabel="Rail" onActiveChange={onActiveChange}>
                <div>Uno</div>
                <div>Due</div>
                <div>Tre</div>
            </SnapRail>,
        );

        // A fast swipe reports several cards at once; index 2 is the least visible
        // and must not win just by arriving last in the batch.
        reportIntersection([
            { index: 1, ratio: 0.9 },
            { index: 2, ratio: 0.65 },
        ]);

        expect(onActiveChange).toHaveBeenCalledWith(1);
    });

    it('ignores entries that are not intersecting', () => {
        const onActiveChange = jest.fn();
        render(
            <SnapRail ariaLabel="Rail" onActiveChange={onActiveChange}>
                <div>Uno</div>
                <div>Due</div>
            </SnapRail>,
        );

        reportIntersection([{ index: 1, ratio: 0 }]);

        expect(onActiveChange).not.toHaveBeenCalled();
    });

    it('marks the active dot as selected', () => {
        render(
            <SnapRail ariaLabel="Rail" showDots>
                <div>Uno</div>
                <div>Due</div>
            </SnapRail>,
        );

        reportIntersection([{ index: 1, ratio: 0.9 }]);

        const dots = screen.getAllByRole('button', { name: /Vai all'elemento/ });
        expect(dots[0]).toHaveAttribute('aria-pressed', 'false');
        expect(dots[1]).toHaveAttribute('aria-pressed', 'true');
    });

    it('supports architectural hairline ticks when indicatorVariant="ticks"', () => {
        const { container } = render(
            <SnapRail ariaLabel="Rail" showDots indicatorVariant="ticks">
                <div>Uno</div>
                <div>Due</div>
            </SnapRail>,
        );

        const group = container.querySelector('[data-indicator-variant="ticks"]');
        expect(group).toBeInTheDocument();

        const buttons = screen.getAllByRole('button', { name: /Vai all'elemento/ });
        expect(buttons[0]).toHaveAttribute('aria-pressed', 'true');
        expect(buttons[0].querySelector('span')).toHaveClass('rounded-none');
        expect(buttons[1].querySelector('span')).toHaveClass('rounded-none');
    });

    it('limits the dots to dotCount so a trailing card gets none', () => {
        render(
            <SnapRail ariaLabel="Rail" showDots dotCount={2}>
                <div>Uno</div>
                <div>Due</div>
                <div>Card archivio</div>
            </SnapRail>,
        );

        expect(screen.getAllByRole('button', { name: /Vai all'elemento/ })).toHaveLength(2);
    });

    it('hides the dots when there is nothing to navigate', () => {
        render(
            <SnapRail ariaLabel="Rail" showDots>
                <div>Uno</div>
            </SnapRail>,
        );

        expect(screen.queryByRole('button', { name: /Vai all'elemento/ })).not.toBeInTheDocument();
    });

    it('scrolls to the requested item when a dot is pressed', () => {
        render(
            <SnapRail ariaLabel="Rail" showDots align="center">
                <div>Uno</div>
                <div>Due</div>
            </SnapRail>,
        );

        fireEvent.click(screen.getAllByRole('button', { name: /Vai all'elemento/ })[1]);

        // Horizontal only: scrollIntoView({ block: 'nearest' }) also scrolled the
        // PAGE, which fought the user scrolling up after clicking "Progetti".
        expect(Element.prototype.scrollBy).toHaveBeenCalledWith(
            expect.objectContaining({ top: 0, behavior: 'smooth' }),
        );
        expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled();
    });

    it('jumps without animation when reduced motion is requested', () => {
        (window.matchMedia as jest.Mock).mockImplementation((query: string) => ({
            matches: query.includes('prefers-reduced-motion'),
            media: query,
            addEventListener: jest.fn(),
            removeEventListener: jest.fn(),
        }));

        render(
            <SnapRail ariaLabel="Rail" showDots>
                <div>Uno</div>
                <div>Due</div>
            </SnapRail>,
        );

        fireEvent.click(screen.getAllByRole('button', { name: /Vai all'elemento/ })[1]);

        expect(Element.prototype.scrollBy).toHaveBeenCalledWith(
            expect.objectContaining({ behavior: 'auto' }),
        );
    });

    it('stops touchstart from reaching the dashboard swipe navigator', () => {
        const onParentTouchStart = jest.fn();
        render(
            <div onTouchStart={onParentTouchStart}>
                <SnapRail ariaLabel="Rail">
                    <div>Uno</div>
                </SnapRail>
            </div>,
        );

        fireEvent.touchStart(screen.getByRole('region', { name: 'Rail' }));

        expect(onParentTouchStart).not.toHaveBeenCalled();
    });

    describe('autoPlay', () => {
        beforeEach(() => {
            jest.useFakeTimers();
        });

        afterEach(() => {
            jest.useRealTimers();
        });

        it('does not advance before the rail is visible', () => {
            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );

            act(() => {
                jest.advanceTimersByTime(5000);
            });

            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();
        });

        it('advances to the next card after the delay once visible', () => {
            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );

            reportRailVisibility(true);

            act(() => {
                jest.advanceTimersByTime(999);
            });
            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();

            act(() => {
                jest.advanceTimersByTime(1);
            });
            expect(Element.prototype.scrollBy).toHaveBeenCalledTimes(1);
        });

        it('never scrolls the page (only the rail, horizontally)', () => {
            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );
            reportRailVisibility(true);

            act(() => {
                jest.advanceTimersByTime(1000);
            });

            expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled();
            expect(Element.prototype.scrollBy).toHaveBeenCalledWith(expect.objectContaining({ top: 0 }));
        });

        it('pauses while the user scrolls the page, then resumes', () => {
            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000} autoPlayResumeDelayMs={2000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );
            reportRailVisibility(true);

            act(() => {
                jest.advanceTimersByTime(500);
            });
            act(() => {
                window.dispatchEvent(new Event('scroll'));
            });
            act(() => {
                jest.advanceTimersByTime(1500);
            });
            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();

            // Quiet period (2 s from the scroll) ends on its own act() boundary…
            act(() => {
                jest.advanceTimersByTime(500);
            });
            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();

            // …then the re-armed advance fires.
            act(() => {
                jest.advanceTimersByTime(1000);
            });
            expect(Element.prototype.scrollBy).toHaveBeenCalledTimes(1);
        });

        it('pauses after a pointerdown, then resumes once the quiet period elapses', () => {
            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000} autoPlayResumeDelayMs={2000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );

            reportRailVisibility(true);
            fireEvent.pointerDown(screen.getByRole('region', { name: 'Rail' }));

            // Quiet period elapses on its own act() boundary — this is what actually
            // flips isPaused back to false and lets the advance effect re-arm with a
            // fresh timer, rather than relying on a timer-scheduled-during-a-timer to
            // fire within the same advanceTimersByTime call.
            act(() => {
                jest.advanceTimersByTime(2000);
            });
            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();

            act(() => {
                jest.advanceTimersByTime(1000);
            });
            expect(Element.prototype.scrollBy).toHaveBeenCalledTimes(1);
        });

        it('pauses after a swipe (touchstart), then resumes once the quiet period elapses', () => {
            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000} autoPlayResumeDelayMs={2000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );

            reportRailVisibility(true);
            fireEvent.touchStart(screen.getByRole('region', { name: 'Rail' }));

            act(() => {
                jest.advanceTimersByTime(2000);
            });
            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();

            act(() => {
                jest.advanceTimersByTime(1000);
            });
            expect(Element.prototype.scrollBy).toHaveBeenCalledTimes(1);
        });

        it('pauses after a dot is pressed, then resumes once the quiet period elapses', () => {
            render(
                <SnapRail ariaLabel="Rail" showDots autoPlay autoPlayDelayMs={1000} autoPlayResumeDelayMs={2000}>
                    <div>Uno</div>
                    <div>Due</div>
                    <div>Tre</div>
                </SnapRail>,
            );

            reportRailVisibility(true);
            fireEvent.click(screen.getAllByRole('button', { name: /Vai all'elemento/ })[1]);
            const callsFromTheClick = (Element.prototype.scrollBy as jest.Mock).mock.calls.length;

            act(() => {
                jest.advanceTimersByTime(2000);
            });
            expect(Element.prototype.scrollBy).toHaveBeenCalledTimes(callsFromTheClick);

            act(() => {
                jest.advanceTimersByTime(1000);
            });
            expect(Element.prototype.scrollBy).toHaveBeenCalledTimes(callsFromTheClick + 1);
        });

        it('pushes the resume back out on a fresh interaction during the quiet period', () => {
            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000} autoPlayResumeDelayMs={2000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );

            reportRailVisibility(true);
            const rail = screen.getByRole('region', { name: 'Rail' });
            fireEvent.pointerDown(rail);

            // A second interaction just before the first quiet period would have
            // elapsed restarts the clock — it must not resume at the original time.
            act(() => {
                jest.advanceTimersByTime(1999);
            });
            fireEvent.pointerDown(rail);

            act(() => {
                jest.advanceTimersByTime(2000);
            });
            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();

            act(() => {
                jest.advanceTimersByTime(1000);
            });
            expect(Element.prototype.scrollBy).toHaveBeenCalledTimes(1);
        });

        it('pauses while scrolled out of view and resumes when back on screen', () => {
            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );

            reportRailVisibility(true);
            reportRailVisibility(false);

            act(() => {
                jest.advanceTimersByTime(5000);
            });
            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();

            reportRailVisibility(true);
            act(() => {
                jest.advanceTimersByTime(1000);
            });
            expect(Element.prototype.scrollBy).toHaveBeenCalledTimes(1);
        });

        it('stops on the last card instead of looping back to the first', () => {
            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );

            // Land on the last card the way a real swipe would, then let auto-play run.
            reportIntersection([{ index: 1, ratio: 0.9 }]);
            reportRailVisibility(true);

            act(() => {
                jest.advanceTimersByTime(5000);
            });

            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();
        });

        it('never starts when reduced motion is requested', () => {
            (window.matchMedia as jest.Mock).mockImplementation((query: string) => ({
                matches: query.includes('prefers-reduced-motion'),
                media: query,
                addEventListener: jest.fn(),
                removeEventListener: jest.fn(),
            }));

            render(
                <SnapRail ariaLabel="Rail" autoPlay autoPlayDelayMs={1000}>
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );

            reportRailVisibility(true);

            act(() => {
                jest.advanceTimersByTime(5000);
            });

            expect(Element.prototype.scrollBy).not.toHaveBeenCalled();
        });

        it('never mounts the visibility observer when autoPlay is off', () => {
            render(
                <SnapRail ariaLabel="Rail">
                    <div>Uno</div>
                    <div>Due</div>
                </SnapRail>,
            );

            expect(() => findObserver(false)).toThrow();
        });
    });
});
