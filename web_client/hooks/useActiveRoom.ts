import { useCallback, useEffect, useMemo, useState } from 'react';
import type { RoomChip } from '@/hooks/useProjectRooms';

/** DOM event: the agent picked a room (`select_room`, useAdkStreamEvents) or the chat went on in
 *  another room on another device (useFollowChatRoom). */
export const ACTIVE_ROOM_EVENT = 'adk-active-room';

const storageKey = (projectId: string) => `active_room:${projectId}`;

function readStoredRoom(projectId: string): string | null {
    try {
        return localStorage.getItem(storageKey(projectId));
    } catch {
        return null;
    }
}

function storeRoom(projectId: string, roomId: string): void {
    try {
        localStorage.setItem(storageKey(projectId), roomId);
    } catch {
        // Private mode / blocked storage: the choice lasts for this page only.
    }
}

interface UseActiveRoomReturn {
    /** Room the next message and uploads belong to; `null` without rooms. */
    activeRoomId: string | null;
    /** The client picks a room. */
    setActiveRoomId: (roomId: string) => void;
    /** When the client last picked a room of this project on this page (ISO), `null` if never. */
    pickedAt: string | null;
}

/**
 * The project's active room (Phase 138: one chat for the whole home).
 *
 * Derived during render: the room the user (or the agent) chose last, else the
 * one remembered for this project, else the newest room. A choice that is not
 * (yet) among `rooms` — a room the agent has just created — takes effect as
 * soon as the rooms listener delivers it.
 */
export function useActiveRoom(projectId: string | null, rooms: RoomChip[]): UseActiveRoomReturn {
    const [chosen, setChosen] = useState<{ projectId: string; roomId: string } | null>(null);
    const [picked, setPicked] = useState<{ projectId: string; at: string } | null>(null);

    const activeRoomId = useMemo(() => {
        if (!projectId || rooms.length === 0) return null;
        const exists = (id: string | null | undefined) => !!id && rooms.some((r) => r.room_id === id);
        if (chosen?.projectId === projectId && exists(chosen.roomId)) return chosen.roomId;
        const stored = readStoredRoom(projectId);
        if (exists(stored)) return stored;
        return rooms[rooms.length - 1].room_id;
    }, [projectId, rooms, chosen]);

    const chooseRoom = useCallback(
        (roomId: string) => {
            if (!projectId) return;
            setChosen({ projectId, roomId });
            storeRoom(projectId, roomId);
        },
        [projectId],
    );

    const setActiveRoomId = useCallback(
        (roomId: string) => {
            if (!projectId) return;
            setPicked({ projectId, at: new Date().toISOString() });
            chooseRoom(roomId);
        },
        [projectId, chooseRoom],
    );

    // The agent, or the chat on another device, moved to another room: the chip follows.
    useEffect(() => {
        const onActiveRoom = (event: Event) => {
            const roomId = (event as CustomEvent<{ roomId?: unknown }>).detail?.roomId;
            if (typeof roomId === 'string') chooseRoom(roomId);
        };
        window.addEventListener(ACTIVE_ROOM_EVENT, onActiveRoom);
        return () => window.removeEventListener(ACTIVE_ROOM_EVENT, onActiveRoom);
    }, [chooseRoom]);

    return { activeRoomId, setActiveRoomId, pickedAt: picked?.projectId === projectId ? picked.at : null };
}
