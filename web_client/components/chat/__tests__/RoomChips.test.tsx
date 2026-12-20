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

const DEFAULT_TAILWIND_PALETTE_REGEX =
    /\b(?:bg|text|border|ring)-(?:white|black|slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)(?:-\d{2,3})?(?:\/\d+)?\b/;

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
});

afterEach(() => {
    MotionGlobalConfig.skipAnimations = false;
});

describe('RoomChips', () => {
    describe('collapsible pulsing rooms launcher', () => {
        it('starts collapsed with a pulsing rooms launcher pill and hides room chips until clicked', () => {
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
            expect(launcher).toHaveTextContent('Stanze');
            expect(launcher).toHaveTextContent('2');
            expect(screen.getByTestId('rooms-launcher-pulse')).toBeInTheDocument();
            expect(screen.queryByRole('toolbar', { name: 'Stanze del progetto' })).not.toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'Cucina' })).not.toBeInTheDocument();
        });

        it('keeps the collapsed launcher minimal without duplicating the active room name and expands horizontally to the right', () => {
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
            expect(launcher).toHaveTextContent('Stanze');
            expect(launcher).not.toHaveTextContent('Bagno');

            fireEvent.click(launcher);
            const toolbar = screen.getByRole('toolbar', { name: 'Stanze del progetto' });
            expect(roomsRow).toContainElement(toolbar);
            expect(launcher.compareDocumentPosition(toolbar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
        });

        it('expands to show all room chips on click, stops pulsing, and collapses on second click', async () => {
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
            expect(screen.queryByTestId('rooms-launcher-pulse')).not.toBeInTheDocument();
            expect(screen.getByRole('toolbar', { name: 'Stanze del progetto' })).toBeInTheDocument();
            expect(screen.getByRole('button', { name: 'Tutte' })).toBeInTheDocument();
            expect(screen.getByRole('button', { name: 'Cucina' })).toBeInTheDocument();
            expect(screen.getByRole('button', { name: 'Nuova stanza' })).toBeInTheDocument();

            fireEvent.click(launcher);
            await waitFor(() => {
                expect(screen.queryByRole('toolbar', { name: 'Stanze del progetto' })).not.toBeInTheDocument();
            });
            expect(launcher).toHaveAttribute('aria-expanded', 'false');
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

    it('supports WCAG 2.2 ArrowRight/ArrowLeft/Home/End keyboard navigation across chips', () => {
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

        const toolbar = screen.getByRole('toolbar', { name: 'Stanze del progetto' });
        const tutte = screen.getByRole('button', { name: 'Tutte' });
        const cucina = screen.getByRole('button', { name: 'Cucina' });
        const nuova = screen.getByRole('button', { name: 'Nuova stanza' });

        tutte.focus();
        fireEvent.keyDown(toolbar, { key: 'ArrowRight' });
        expect(document.activeElement).toBe(cucina);

        fireEvent.keyDown(toolbar, { key: 'End' });
        expect(document.activeElement).toBe(nuova);

        fireEvent.keyDown(toolbar, { key: 'Home' });
        expect(document.activeElement).toBe(tutte);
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

        it('is one button for the selected room only, visible even while rooms launcher is collapsed', () => {
            const onOpenRoom = renderWithSheet('r_bagno', { expand: false });

            const buttons = screen.getAllByRole('button', { name: /^Scheda / });
            expect(buttons).toHaveLength(1);
            fireEvent.click(screen.getByRole('button', { name: 'Scheda Bagno' }));
            expect(onOpenRoom).toHaveBeenCalledWith('r_bagno');
        });

        it.each(['all', 'generale'])('is not shown with "%s" selected', (filter) => {
            renderWithSheet(filter);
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
    });
});
