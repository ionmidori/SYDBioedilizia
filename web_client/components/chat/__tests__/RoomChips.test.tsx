import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MotionGlobalConfig } from 'framer-motion';
import { RoomChips } from '../RoomChips';
import { roomsApi } from '@/lib/rooms-api';
import type { RoomChip } from '@/hooks/useProjectRooms';

let mockReducedMotion = false;

jest.mock('framer-motion', () => {
    const actual = jest.requireActual('framer-motion');
    return {
        ...actual,
        useReducedMotion: () => mockReducedMotion,
    };
});

jest.mock('@/lib/rooms-api', () => ({
    roomsApi: { createRoom: jest.fn(), listRooms: jest.fn() },
}));

// Dialog on desktop / Vaul drawer on mobile: the switch is not under test here.
jest.mock('@/components/ui/responsive-drawer', () => ({
    ResponsiveDrawer: ({ open, title, children }: { open?: boolean; title?: string; children: React.ReactNode }) =>
        open ? (
            <div role="dialog" aria-label={title}>
                {children}
            </div>
        ) : null,
}));

const createRoom = roomsApi.createRoom as jest.Mock;

const ROOMS: RoomChip[] = [
    { room_id: 'r_cucina', label: 'Cucina', room_type: 'cucina' },
    { room_id: 'r_bagno', label: 'Bagno', room_type: 'bagno' },
];

const MANY_ROOMS: RoomChip[] = Array.from({ length: 10 }, (_, idx) => ({
    room_id: `r_${idx + 1}`,
    label: `Stanza ${idx + 1}`,
    room_type: idx % 2 === 0 ? 'bagno' : 'cucina',
}));

const DEFAULT_TAILWIND_PALETTE_REGEX =
    /\b(?:bg|text|border|ring)-(?:white|black|slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)(?:-\d{2,3})?(?:\/\d+)?\b/;

let resizeCallback: ResizeObserverCallback | null = null;
const originalResizeObserver = global.ResizeObserver;

function attachOverflowLayout(el: HTMLElement, layout: { scrollWidth: number; clientWidth: number; scrollLeft: number }) {
    Object.defineProperty(el, 'scrollWidth', { configurable: true, get: () => layout.scrollWidth });
    Object.defineProperty(el, 'clientWidth', { configurable: true, get: () => layout.clientWidth });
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
    init: { pointerType?: string; pointerId?: number; button?: number; clientX?: number } = {},
): Event {
    const event = new MouseEvent(type, {
        bubbles: true,
        cancelable: true,
        button: init.button ?? 0,
        clientX: init.clientX ?? 0,
    });
    Object.defineProperty(event, 'pointerType', { configurable: true, value: init.pointerType ?? 'mouse' });
    Object.defineProperty(event, 'pointerId', { configurable: true, value: init.pointerId ?? 1 });
    return event;
}

function renderChips(activeRoomId: string | null = 'r_bagno', { expand = true } = {}) {
    const onSelect = jest.fn();
    render(<RoomChips projectId="p1" rooms={ROOMS} activeRoomId={activeRoomId} onSelect={onSelect} />);
    if (expand) {
        fireEvent.click(screen.getByTestId('rooms-launcher'));
    }
    return onSelect;
}

beforeEach(() => {
    jest.clearAllMocks();
    mockReducedMotion = false;
    MotionGlobalConfig.skipAnimations = true;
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
    MotionGlobalConfig.skipAnimations = false;
    global.ResizeObserver = originalResizeObserver;
});

describe('RoomChips', () => {
    describe('Hybrid A+B collapsible pulsing rooms launcher', () => {
        it('starts collapsed on "Tutte" with neutral LayoutGrid launcher, count badge, pulse ring, and hidden chips', () => {
            render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_bagno"
                    viewFilter="all"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                />,
            );

            const launcher = screen.getByTestId('rooms-launcher');
            expect(launcher).toHaveAttribute('aria-expanded', 'false');
            expect(launcher).toHaveAttribute('aria-controls');
            expect(launcher).toHaveAttribute('data-room-icon', 'all');
            expect(launcher).toHaveAttribute('data-filter-active', 'false');
            expect(launcher).toHaveClass('h-11', 'w-11', 'md:h-9', 'md:w-9', 'rounded-full', 'border-line', 'bg-surface');
            expect(screen.getByText('Stanze (2)')).toHaveClass('sr-only');
            expect(launcher).toHaveAccessibleName('Stanze (2)');
            expect(screen.getByTestId('rooms-launcher-pulse')).toBeInTheDocument();
            const badge = screen.getByTestId('rooms-launcher-badge');
            expect(badge).toHaveTextContent('2');
            expect(badge).toHaveAttribute('aria-hidden', 'true');
            expect(screen.queryByRole('toolbar', { name: 'Stanze del progetto' })).not.toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'Cucina' })).not.toBeInTheDocument();
        });

        it('shows active room icon and primary highlight when collapsed on a filtered room without leaking room name into accessible name', () => {
            render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_bagno"
                    viewFilter="r_bagno"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                />,
            );

            const roomsRow = screen.getByTestId('rooms-bar-row');
            const launcher = screen.getByTestId('rooms-launcher');
            expect(roomsRow).toHaveClass('flex', 'items-center');
            expect(roomsRow).not.toHaveClass('flex-col-reverse');
            expect(launcher).toHaveAttribute('data-room-icon', 'bagno');
            expect(launcher).toHaveAttribute('data-filter-active', 'true');
            expect(launcher).toHaveClass('border-primary', 'bg-primary-subtle/40');
            expect(launcher).toHaveAccessibleName('Stanze (2)');
            expect(launcher).toHaveAccessibleDescription('Filtro attivo: Bagno');
            expect(launcher).not.toHaveTextContent('Bagno');
            expect(screen.getByTestId('rooms-launcher-badge')).toHaveTextContent('2');
            expect(screen.getByTestId('rooms-launcher-pulse')).toBeInTheDocument();

            fireEvent.click(launcher);
            expect(launcher).not.toHaveAttribute('aria-describedby');
            const toolbar = screen.getByRole('toolbar', { name: 'Stanze del progetto' });
            expect(roomsRow).toContainElement(toolbar);
            expect(launcher.compareDocumentPosition(toolbar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
        });

        it('falls back safely to neutral LayoutGrid state when viewFilter references a missing room', () => {
            render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_deleted"
                    viewFilter="r_deleted"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                    onOpenRoom={jest.fn()}
                />,
            );

            const launcher = screen.getByTestId('rooms-launcher');
            expect(launcher).toHaveAttribute('data-room-icon', 'all');
            expect(launcher).toHaveAttribute('data-filter-active', 'false');
            expect(launcher).toHaveClass('border-line', 'bg-surface');
            expect(screen.queryByRole('button', { name: /^Scheda / })).not.toBeInTheDocument();
        });

        it('caps the notification count badge at 9+ when there are more than 9 rooms', () => {
            render(
                <RoomChips
                    projectId="p1"
                    rooms={MANY_ROOMS}
                    activeRoomId="r_1"
                    viewFilter="all"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                />,
            );

            expect(screen.getByTestId('rooms-launcher-badge')).toHaveTextContent('9+');
            expect(screen.getByTestId('rooms-launcher')).toHaveAccessibleName('Stanze (10)');
        });

        it('expands to show all room chips on click, stops pulsing, hides badge, and collapses on second click', async () => {
            render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_bagno"
                    viewFilter="all"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                />,
            );

            const launcher = screen.getByTestId('rooms-launcher');
            fireEvent.click(launcher);

            expect(launcher).toHaveAttribute('aria-expanded', 'true');
            expect(launcher).toHaveClass('border-primary', 'bg-primary-subtle');
            expect(screen.queryByTestId('rooms-launcher-pulse')).not.toBeInTheDocument();
            expect(screen.queryByTestId('rooms-launcher-badge')).not.toBeInTheDocument();
            expect(screen.getByRole('toolbar', { name: 'Stanze del progetto' })).toBeInTheDocument();
            expect(screen.getByRole('button', { name: 'Tutte' })).toBeInTheDocument();
            expect(screen.getByRole('button', { name: 'Cucina' })).toBeInTheDocument();
            expect(screen.getByRole('button', { name: 'Nuova stanza' })).toBeInTheDocument();

            fireEvent.click(launcher);
            await waitFor(() => {
                expect(screen.queryByRole('toolbar', { name: 'Stanze del progetto' })).not.toBeInTheDocument();
            });
            expect(launcher).toHaveAttribute('aria-expanded', 'false');
            expect(screen.getByTestId('rooms-launcher-badge')).toHaveTextContent('2');
        });

        it('collapses on capture-phase Escape without closing floating ChatWidget and restores focus to launcher', async () => {
            const observedDefaultPrevented: boolean[] = [];
            const bubbleChatWidgetListener = (e: KeyboardEvent) => {
                if (e.key === 'Escape') observedDefaultPrevented.push(e.defaultPrevented);
            };
            window.addEventListener('keydown', bubbleChatWidgetListener);

            try {
                render(
                    <RoomChips
                        projectId="p1"
                        rooms={ROOMS}
                        activeRoomId="r_bagno"
                        viewFilter="all"
                        onSelect={jest.fn()}
                        onSelectFilter={jest.fn()}
                    />,
                );

                const launcher = screen.getByTestId('rooms-launcher');
                fireEvent.click(launcher);
                const cucina = screen.getByRole('button', { name: 'Cucina' });
                cucina.focus();

                act(() => {
                    window.dispatchEvent(
                        new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }),
                    );
                });

                await waitFor(() => {
                    expect(screen.queryByRole('toolbar', { name: 'Stanze del progetto' })).not.toBeInTheDocument();
                });
                expect(observedDefaultPrevented).toEqual([true]);
                expect(launcher).toHaveFocus();
            } finally {
                window.removeEventListener('keydown', bubbleChatWidgetListener);
            }
        });

        it('disables the pulsing attention ring when user prefers reduced motion', () => {
            mockReducedMotion = true;
            render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_bagno"
                    viewFilter="all"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                />,
            );

            expect(screen.getByTestId('rooms-launcher')).toBeInTheDocument();
            expect(screen.queryByTestId('rooms-launcher-pulse')).not.toBeInTheDocument();
        });

        it('uses WCAG 2.2 AA touch targets, M3 semantic roles, and avoids outline-none / transition-all', () => {
            const { container } = render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_bagno"
                    viewFilter="r_bagno"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                    onOpenRoom={jest.fn()}
                />,
            );

            fireEvent.click(screen.getByTestId('rooms-launcher'));

            const buttons = screen.getAllByRole('button');
            buttons.forEach((btn) => {
                expect(btn.className).toContain('h-11');
                expect(btn.className).toContain('touch-manipulation');
                expect(btn.className).toContain('select-none');
                expect(btn.className).toContain('focus-visible:outline-hidden');
                expect(btn.className).toContain('focus-visible:ring-2');
            });

            container.querySelectorAll<HTMLElement>('[class]').forEach((el) => {
                if (typeof el.className !== 'string') return;
                expect(el.className).not.toMatch(DEFAULT_TAILWIND_PALETTE_REGEX);
                expect(el.className).not.toContain('outline-none');
                expect(el.className).not.toContain('transition-all');
            });
        });
    });

    it('shows one chip per room with the active one pressed', () => {
        renderChips();
        expect(screen.getByRole('toolbar', { name: 'Stanze del progetto' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Bagno' })).toHaveAttribute('aria-pressed', 'true');
        expect(screen.getByRole('button', { name: 'Cucina' })).toHaveAttribute('aria-pressed', 'false');
    });

    it('selects a room on tap', () => {
        const onSelect = renderChips();
        fireEvent.click(screen.getByRole('button', { name: 'Cucina' }));
        expect(onSelect).toHaveBeenCalledWith('r_cucina');
    });

    it('creates a room named after its type and makes it active', async () => {
        createRoom.mockResolvedValue({ room_id: 'r_new', label: 'Camera', room_type: 'camera' });
        const onSelect = renderChips();

        fireEvent.click(screen.getByRole('button', { name: 'Nuova stanza' }));
        const dialog = screen.getByRole('dialog', { name: 'Nuova stanza' });
        fireEvent.click(screen.getByRole('button', { name: 'Camera' }));
        expect(dialog).toContainElement(screen.getByRole('button', { name: 'Camera', pressed: true }));
        fireEvent.click(screen.getByRole('button', { name: 'Crea stanza' }));

        await waitFor(() => expect(onSelect).toHaveBeenCalledWith('r_new'));
        expect(createRoom).toHaveBeenCalledWith('p1', { label: 'Camera', room_type: 'camera' });
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('uses the typed name', async () => {
        createRoom.mockResolvedValue({ room_id: 'r_new', label: 'Bagno ospiti', room_type: 'bagno' });
        renderChips();

        fireEvent.click(screen.getByRole('button', { name: 'Nuova stanza' }));
        fireEvent.change(screen.getByLabelText('Nome (facoltativo)'), { target: { value: '  Bagno ospiti ' } });
        fireEvent.click(screen.getByRole('button', { name: 'Crea stanza' }));

        await waitFor(() =>
            expect(createRoom).toHaveBeenCalledWith('p1', { label: 'Bagno ospiti', room_type: 'bagno' }),
        );
    });

    it('keeps the form open with an error when the room is not created', async () => {
        createRoom.mockRejectedValue({ status: 409 });
        const onSelect = renderChips();

        fireEvent.click(screen.getByRole('button', { name: 'Nuova stanza' }));
        fireEvent.click(screen.getByRole('button', { name: 'Crea stanza' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Non è stato possibile creare la stanza');
        expect(screen.getByRole('dialog')).toBeInTheDocument();
        expect(onSelect).not.toHaveBeenCalled();
    });

    it('renders "Tutte" chip, message counts, and routes clicks to onSelectFilter', () => {
        const onSelect = jest.fn();
        const onSelectFilter = jest.fn();
        const counts = new Map([['r_bagno', 3]]);

        render(
            <RoomChips
                projectId="p1"
                rooms={ROOMS}
                activeRoomId="r_bagno"
                viewFilter="all"
                roomMessageCounts={counts}
                onSelect={onSelect}
                onSelectFilter={onSelectFilter}
            />,
        );

        fireEvent.click(screen.getByTestId('rooms-launcher'));

        const tutteBtn = screen.getByRole('button', { name: 'Tutte' });
        expect(tutteBtn).toHaveAttribute('aria-pressed', 'true');
        const bagnoBtn = screen.getByRole('button', {
            name: 'Bagno, 3 messaggi, stanza attiva per i nuovi messaggi',
        });
        expect(bagnoBtn).toHaveAttribute('aria-pressed', 'false');
        expect(bagnoBtn).toHaveTextContent('3');

        fireEvent.click(bagnoBtn);
        expect(onSelectFilter).toHaveBeenCalledWith('r_bagno');
        expect(onSelect).not.toHaveBeenCalled();

        fireEvent.click(tutteBtn);
        expect(onSelectFilter).toHaveBeenCalledWith('all');
    });

    it('supports WCAG 2.2 ArrowRight/ArrowLeft/Home/End keyboard navigation and scrolls focused chip into view', () => {
        const scrollIntoViewMock = jest.fn();
        const originalScrollIntoView = HTMLElement.prototype.scrollIntoView;
        HTMLElement.prototype.scrollIntoView = scrollIntoViewMock;

        try {
            const { rerender } = render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_bagno"
                    viewFilter="all"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                />,
            );

            fireEvent.click(screen.getByTestId('rooms-launcher'));

            const toolbar = screen.getByRole('toolbar', { name: 'Stanze del progetto' });
            const tutte = screen.getByRole('button', { name: 'Tutte' });
            const cucina = screen.getByRole('button', { name: 'Cucina' });
            const nuova = screen.getByRole('button', { name: 'Nuova stanza' });

            tutte.focus();
            fireEvent.keyDown(toolbar, { key: 'ArrowRight' });
            expect(document.activeElement).toBe(cucina);
            expect(scrollIntoViewMock).toHaveBeenLastCalledWith({
                inline: 'nearest',
                block: 'nearest',
                behavior: 'smooth',
            });

            fireEvent.keyDown(toolbar, { key: 'End' });
            expect(document.activeElement).toBe(nuova);

            mockReducedMotion = true;
            rerender(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_bagno"
                    viewFilter="all"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                />,
            );

            fireEvent.keyDown(toolbar, { key: 'Home' });
            expect(document.activeElement).toBe(tutte);
            expect(scrollIntoViewMock).toHaveBeenLastCalledWith({
                inline: 'nearest',
                block: 'nearest',
                behavior: 'auto',
            });
        } finally {
            HTMLElement.prototype.scrollIntoView = originalScrollIntoView;
        }
    });

    describe('desktop horizontal drag-to-scroll, wheel, and edge fades', () => {
        it('enables cursor-grab, edge fades, mouse drag without accidental selection, normal clicks, and horizontal wheel scroll', () => {
            const onSelectFilter = jest.fn();
            render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_bagno"
                    viewFilter="all"
                    onSelect={jest.fn()}
                    onSelectFilter={onSelectFilter}
                />,
            );

            fireEvent.click(screen.getByTestId('rooms-launcher'));
            const track = screen.getByTestId('room-chips-scroll');
            const layout = { scrollWidth: 640, clientWidth: 260, scrollLeft: 0 };
            attachOverflowLayout(track, layout);
            act(() => {
                resizeCallback?.([], {} as ResizeObserver);
            });

            const leftFade = screen.getByTestId('room-chips-fade-left');
            const rightFade = screen.getByTestId('room-chips-fade-right');

            expect(track).toHaveAttribute('data-overflow', 'true');
            expect(track).toHaveClass('cursor-grab', 'snap-x', 'py-0.5', 'px-0.5');
            expect(leftFade).toHaveClass('opacity-0');
            expect(rightFade).toHaveClass('opacity-100');

            // Real mouse drag past 6px threshold moves scrollLeft 1:1 and suppresses trailing click
            const cucina = screen.getByRole('button', { name: 'Cucina' });
            fireEvent(cucina, createPointerEvent('pointerdown', { clientX: 200 }));
            fireEvent(window, createPointerEvent('pointermove', { clientX: 120 }));
            expect(layout.scrollLeft).toBe(80);
            expect(track).toHaveAttribute('data-dragging', 'true');
            expect(track).toHaveClass('cursor-grabbing');
            expect(track).not.toHaveClass('snap-x');

            fireEvent(window, createPointerEvent('pointerup', { clientX: 120 }));
            fireEvent.click(cucina);
            expect(onSelectFilter).not.toHaveBeenCalled();
            expect(track).toHaveAttribute('data-dragging', 'false');
            expect(track).toHaveClass('cursor-grab', 'snap-x');

            // Normal click without drag selects Cucina immediately
            fireEvent.click(cucina);
            expect(onSelectFilter).toHaveBeenCalledWith('r_cucina');

            // Vertical wheel scrolls horizontally and reveals left fade
            const wheelEvent = new WheelEvent('wheel', { deltaY: 60, bubbles: true, cancelable: true });
            fireEvent(track, wheelEvent);
            expect(wheelEvent.defaultPrevented).toBe(true);
            expect(layout.scrollLeft).toBe(140);
            expect(leftFade).toHaveClass('opacity-100');
        });
    });

    describe('"Scheda <stanza>" button (decision D2)', () => {
        const ROOMS_WITH_GENERAL: RoomChip[] = [...ROOMS, { room_id: 'generale', label: 'Generale', room_type: 'altro' }];

        function renderWithSheet(viewFilter: string, { expand = false } = {}) {
            const onOpenRoom = jest.fn();
            render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS_WITH_GENERAL}
                    activeRoomId="r_bagno"
                    viewFilter={viewFilter}
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                    onOpenRoom={onOpenRoom}
                />,
            );
            if (expand) {
                fireEvent.click(screen.getByTestId('rooms-launcher'));
            }
            return onOpenRoom;
        }

        it('is hidden while rooms launcher is collapsed and appears once expanded for the selected room only', () => {
            const onOpenRoom = renderWithSheet('r_bagno', { expand: false });

            expect(screen.queryByRole('button', { name: /^Scheda / })).not.toBeInTheDocument();
            expect(screen.queryByTestId('room-sheet-row')).not.toBeInTheDocument();

            fireEvent.click(screen.getByTestId('rooms-launcher'));
            const buttons = screen.getAllByRole('button', { name: /^Scheda / });
            expect(buttons).toHaveLength(1);
            fireEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
            expect(onOpenRoom).toHaveBeenCalledWith('r_bagno');
        });

        it.each(['all', 'generale'])('is not shown with "%s" selected even when expanded', (filter) => {
            renderWithSheet(filter, { expand: true });
            expect(screen.queryByRole('button', { name: /^Scheda / })).not.toBeInTheDocument();
        });

        it('is not shown without onOpenRoom', () => {
            renderChips('r_bagno');
            expect(screen.queryByRole('button', { name: /^Scheda / })).not.toBeInTheDocument();
        });

        it('renders on its own dedicated row above the rooms bar, not on the same horizontal line', () => {
            renderWithSheet('r_bagno', { expand: true });
            const sheetRow = screen.getByTestId('room-sheet-row');
            const roomsRow = screen.getByTestId('rooms-bar-row');
            const action = screen.getByRole('button', { name: 'Scheda Bagno' });

            expect(sheetRow).toContainElement(action);
            expect(roomsRow).not.toContainElement(action);
            expect(screen.getByTestId('room-chips-scroll')).not.toContainElement(action);
            expect(sheetRow.compareDocumentPosition(roomsRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
        });

        it('keeps roving toolbar arrows scoped to the rooms row while Scheda stays independently focusable', () => {
            renderWithSheet('r_bagno', { expand: true });
            const toolbar = screen.getByRole('toolbar', { name: 'Stanze del progetto' });
            const tutte = screen.getByRole('button', { name: 'Tutte' });
            const nuova = screen.getByRole('button', { name: 'Nuova stanza' });
            tutte.focus();

            fireEvent.keyDown(toolbar, { key: 'End' });
            expect(document.activeElement).toBe(nuova);
            fireEvent.keyDown(toolbar, { key: 'ArrowRight' });
            expect(document.activeElement).toBe(tutte);
        });

        it('preserves expanded state and mounted Scheda opener while hidden on mobile so useOpenerFocus restores cleanly', () => {
            const onOpenRoom = jest.fn();
            const { rerender } = render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS_WITH_GENERAL}
                    activeRoomId="r_bagno"
                    viewFilter="r_bagno"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                    onOpenRoom={onOpenRoom}
                    hidden={false}
                />,
            );

            fireEvent.click(screen.getByTestId('rooms-launcher'));
            const schedaBtn = screen.getByRole('button', { name: 'Scheda Bagno' });
            expect(schedaBtn.isConnected).toBe(true);

            // Mobile RoomSheet hides the bar via CSS without collapsing isExpanded
            rerender(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS_WITH_GENERAL}
                    activeRoomId="r_bagno"
                    viewFilter="r_bagno"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                    onOpenRoom={onOpenRoom}
                    hidden={true}
                />,
            );

            const bar = screen.getByTestId('room-chips-bar');
            expect(bar).toHaveClass('hidden');
            expect(bar).toHaveAttribute('aria-hidden', 'true');
            expect(schedaBtn.isConnected).toBe(true);
            expect(screen.queryByTestId('rooms-launcher-pulse')).not.toBeInTheDocument();

            // Escape while hidden must not collapse the bar behind the mobile sheet
            act(() => {
                window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }));
            });

            // Closing mobile RoomSheet reveals the bar with the same connected opener node
            rerender(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS_WITH_GENERAL}
                    activeRoomId="r_bagno"
                    viewFilter="r_bagno"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                    onOpenRoom={onOpenRoom}
                    hidden={false}
                />,
            );

            expect(bar).not.toHaveClass('hidden');
            expect(screen.getByTestId('rooms-launcher')).toHaveAttribute('aria-expanded', 'true');
            expect(screen.getByRole('button', { name: 'Scheda Bagno' })).toBe(schedaBtn);
        });

        it('shows a dedicated Italian message when room creation fails with ROOM_LIMIT_REACHED', async () => {
            createRoom.mockRejectedValueOnce({
                error_code: 'ROOM_LIMIT_REACHED',
                message: 'Room limit reached',
            });

            render(
                <RoomChips
                    projectId="p1"
                    rooms={ROOMS}
                    activeRoomId="r_bagno"
                    viewFilter="all"
                    onSelect={jest.fn()}
                    onSelectFilter={jest.fn()}
                />,
            );

            fireEvent.click(screen.getByTestId('rooms-launcher'));
            fireEvent.click(screen.getByRole('button', { name: 'Nuova stanza' }));
            fireEvent.click(screen.getByRole('button', { name: 'Crea stanza' }));

            expect(
                await screen.findByText(
                    'Hai raggiunto il numero massimo di stanze per questo progetto. Usa o rinomina una stanza esistente.',
                ),
            ).toBeInTheDocument();
        });
    });
});
