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
            useFollowChatRoom({ projectId, rooms, history, messages, status });
            const filter = useRoomFilter({ projectId, rooms, onSelectActiveRoom: active.setActiveRoomId });
            return { ...active, ...filter };
        },
        { initialProps },
    );
}

beforeEach(() => localStorage.clear());

describe('useFollowChatRoom', () => {
    it('opens on the last room used in the chat, not on the one this device remembers', () => {
        localStorage.setItem('active_room:p1', 'r_soggiorno');
        const page = openPage({ history: [saved('m1', 41, 'r_cucina'), saved('m2', 42, 'r_bagno', 'assistant')] });
        expect(page.result.current.activeRoomId).toBe('r_bagno');
    });

    it('follows a message written on another device while the page is open, filter included', () => {
        const first = [saved('m1', 41, 'r_cucina')];
        const page = openPage({ history: first });
        act(() => page.result.current.selectFilter('r_soggiorno'));

        page.rerender({ history: [...first, saved('m2', 42, 'r_bagno')] });
        expect(page.result.current.activeRoomId).toBe('r_bagno');
        expect(page.result.current.roomFilter).toBe('r_bagno');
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

    it('keeps the chip picked while SYD was answering this page', () => {
        const page = openPage({ messages: [shown('u1')], status: 'submitted' });
        page.rerender({ messages: [shown('u1'), shown('a1', 'assistant')], status: 'streaming' });
        act(() => page.result.current.setActiveRoomId('r_cucina'));

        const history = [saved('u1', 41, 'r_bagno'), saved('a1', 42, 'r_bagno', 'assistant')];
        page.rerender({ messages: [shown('u1'), shown('a1', 'assistant')], status: 'ready', history });
        expect(page.result.current.activeRoomId).toBe('r_cucina');

        page.unmount();
        expect(openPage({ history }).result.current.activeRoomId).toBe('r_cucina');
    });

    it('recognises its own reply when its id comes with the end of the turn', () => {
        const page = openPage({ messages: [shown('u1')], status: 'submitted' });
        act(() => page.result.current.setActiveRoomId('r_cucina'));
        page.rerender({ messages: [shown('u1'), shown('a1', 'assistant')], status: 'ready' });
        page.rerender({ history: [saved('a1', 42, 'r_bagno', 'assistant')] });
        expect(page.result.current.activeRoomId).toBe('r_cucina');
    });

    it('does not go back to an older room when messages are cleared', () => {
        const history = [saved('m1', 41, 'r_bagno'), saved('m2', 42, 'r_cucina')];
        const page = openPage({ history });
        page.rerender({ history: history.slice(0, 1) });
        expect(page.result.current.activeRoomId).toBe('r_cucina');
    });

    it('waits for a room the listener has not delivered yet, and skips tool results', () => {
        const history = [saved('m1', 41, 'r_bagno'), saved('t1', 42, 'r_cucina', 'tool')];
        const page = openPage({ rooms: [KITCHEN, BATH], history });
        expect(page.result.current.activeRoomId).toBe('r_bagno');

        const longer = [...history, saved('m2', 43, 'r_soggiorno')];
        page.rerender({ rooms: [KITCHEN, BATH], history: longer });
        expect(page.result.current.activeRoomId).toBe('r_bagno');
        page.rerender({ rooms: ROOMS, history: longer });
        expect(page.result.current.activeRoomId).toBe('r_soggiorno');
    });
});
