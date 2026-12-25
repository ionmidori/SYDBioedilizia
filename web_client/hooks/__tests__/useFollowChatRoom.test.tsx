import { act, renderHook } from '@testing-library/react';
import type { ChatStatus, UIMessage } from 'ai';
import type { Message } from '@/types/chat';
import { useActiveRoom } from '../useActiveRoom';
import { useFollowChatRoom } from '../useFollowChatRoom';
import type { RoomChip } from '../useProjectRooms';
import { useRoomFilter } from '../useRoomFilter';

const KITCHEN: RoomChip = { room_id: 'r_cucina', label: 'Cucina', room_type: 'cucina' };
const BATH: RoomChip = { room_id: 'r_bagno', label: 'Bagno', room_type: 'bagno' };
const LIVING: RoomChip = { room_id: 'r_soggiorno', label: 'Soggiorno', room_type: 'soggiorno' };
const ROOMS = [KITCHEN, BATH, LIVING];

const saved = (id: string, minute: number, roomId?: string, role: Message['role'] = 'user') =>
    ({ id, role, content: id, roomId, timestamp: `2026-12-24T21:${minute}:00.000Z` }) as Message;
const shown = (id: string, role: UIMessage['role'] = 'user'): UIMessage => ({ id, role, parts: [] });

interface Props {
    projectId?: string;
    rooms?: RoomChip[];
    history?: Message[];
    messages?: UIMessage[];
    status?: ChatStatus;
}

/** A page with the chat open: the same hooks, in the same order, as the provider and the widget. */
function openPage(initialProps: Props) {
    return renderHook(
        ({ projectId = 'p1', rooms = ROOMS, history = [], messages = [], status = 'ready' }: Props) => {
            const active = useActiveRoom(projectId, rooms);
            useFollowChatRoom({ projectId, rooms, pickedAt: active.pickedAt, history, messages, status });
            const filter = useRoomFilter({ projectId, rooms, onSelectActiveRoom: active.setActiveRoomId });
            return { ...active, ...filter };
        },
        { initialProps },
    );
}

const at = (minute: number) => jest.setSystemTime(new Date(`2026-12-24T21:${minute}:00.000Z`));

beforeEach(() => {
    localStorage.clear();
    jest.useFakeTimers();
    at(50);
});
afterEach(() => jest.useRealTimers());

describe('useFollowChatRoom', () => {
    it('opens on the last room used in the chat, not on the one this device remembers', () => {
        localStorage.setItem('active_room:p1', 'r_soggiorno');
        const history = [saved('m1', 41, 'r_cucina'), saved('t1', 42, 'r_cucina', 'tool'), saved('a1', 43, 'r_bagno', 'assistant')];
        expect(openPage({ history }).result.current.activeRoomId).toBe('r_bagno');
    });

    it('follows a message written on another device while the page is open, filter included', () => {
        const first = [saved('m1', 41, 'r_cucina')];
        const page = openPage({ history: first });
        act(() => page.result.current.selectFilter('r_soggiorno'));

        page.rerender({ history: [...first, saved('m2', 51, 'r_bagno')] });
        expect(page.result.current.activeRoomId).toBe('r_bagno');
        expect(page.result.current.roomFilter).toBe('r_bagno');
        // Another one right after, sent before the first arrived here.
        page.rerender({ history: [...first, saved('m2', 51, 'r_bagno'), saved('m3', 52, 'r_cucina')] });
        expect(page.result.current.activeRoomId).toBe('r_cucina');
    });

    it('keeps the chip picked here until the chat moves on, also after a reload', () => {
        const history = [saved('m1', 41, 'r_cucina')];
        const page = openPage({ history });
        act(() => page.result.current.setActiveRoomId('r_bagno'));
        page.rerender({ history: [...history] });
        expect(page.result.current.activeRoomId).toBe('r_bagno');

        page.unmount();
        expect(openPage({ history }).result.current.activeRoomId).toBe('r_bagno');
    });

    it('keeps the pick after a reload when the clock of this device is behind', () => {
        at(30);
        const history = [saved('m1', 41, 'r_cucina')];
        const page = openPage({ history });
        act(() => page.result.current.setActiveRoomId('r_bagno'));
        page.unmount();
        expect(openPage({ history }).result.current.activeRoomId).toBe('r_bagno');
    });

    it('keeps the chip picked before the history loads or while SYD answers another device', () => {
        const page = openPage({});
        act(() => page.result.current.setActiveRoomId('r_bagno'));

        const reply = saved('a1', 52, 'r_cucina', 'assistant');
        page.rerender({ history: [reply] });
        page.rerender({ history: [saved('m1', 49, 'r_cucina'), reply] });
        expect(page.result.current.activeRoomId).toBe('r_bagno');
    });

    it('does not follow the turns made on this page', () => {
        const messages = [shown('u1')];
        const page = openPage({ messages, status: 'submitted' });
        act(() => {
            window.dispatchEvent(new CustomEvent('adk-active-room', { detail: { roomId: 'r_soggiorno' } }));
        });
        // SYD's reply about several rooms has no room: only the client's message has one.
        const history = [saved('u1', 51, 'r_bagno'), saved('a1', 52, undefined, 'assistant')];
        page.rerender({ messages, status: 'ready', history });
        expect(page.result.current.activeRoomId).toBe('r_soggiorno');

        page.unmount();
        expect(openPage({ history }).result.current.activeRoomId).toBe('r_soggiorno');
    });

    it('does not go back to an older room when messages are cleared', () => {
        const history = [saved('m1', 41, 'r_bagno'), saved('m2', 42, 'r_cucina')];
        const page = openPage({ history });
        page.rerender({ history: history.slice(0, 1) });
        expect(page.result.current.activeRoomId).toBe('r_cucina');
    });

    it('waits for a room the listener has not delivered yet', () => {
        const history = [saved('m1', 41, 'r_soggiorno')];
        const page = openPage({ rooms: [KITCHEN, BATH], history });
        expect(page.result.current.activeRoomId).toBe('r_bagno');
        page.rerender({ rooms: ROOMS, history });
        expect(page.result.current.activeRoomId).toBe('r_soggiorno');
    });
});
