import React from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RoomSheetHost } from '../RoomSheetHost';
import { openRoomSheet } from '@/lib/room-sheet-url';
import { useMediaQuery } from '@/hooks/use-media-query';
import type { RoomChip } from '@/hooks/useProjectRooms';

jest.mock('@/hooks/use-media-query', () => ({ useMediaQuery: jest.fn(() => true) }));
jest.mock('../RoomSheet', () => ({
  RoomSheet: ({ roomId }: { roomId: string }) => <p>Contenuto di {roomId}</p>,
}));

const ROOMS: RoomChip[] = [
  { room_id: 'r_bagno', label: 'Bagno', room_type: 'bagno' },
  { room_id: 'r_cucina', label: 'Cucina', room_type: 'cucina' },
];
const param = () => new URLSearchParams(window.location.search).get('scheda');

beforeEach(() => {
  (useMediaQuery as jest.Mock).mockReturnValue(true);
  window.history.replaceState(null, '', '/dashboard');
});

describe('RoomSheetHost (?scheda=)', () => {
  it('opens the sheet named in a link', async () => {
    window.history.replaceState(null, '', '/dashboard?scheda=r_cucina');
    render(<RoomSheetHost projectId="chat-1" rooms={ROOMS} />);

    expect(await screen.findByRole('dialog', { name: 'Scheda Cucina' })).toBeInTheDocument();
    expect(screen.getByText('Contenuto di r_cucina')).toBeInTheDocument();
  });

  it('opens when a room is opened from elsewhere, and its X takes the param away', async () => {
    render(<RoomSheetHost projectId="chat-1" rooms={ROOMS} />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    act(() => openRoomSheet('r_bagno'));
    await screen.findByRole('dialog', { name: 'Scheda Bagno' });
    await userEvent.click(screen.getByRole('button', { name: 'Chiudi Scheda Bagno' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(param()).toBeNull();
  });

  it('opens nothing for a room that is not in the project', () => {
    window.history.replaceState(null, '', '/dashboard?scheda=r_sconosciuta');
    render(<RoomSheetHost projectId="chat-1" rooms={ROOMS} />);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('opens nothing without a project', () => {
    window.history.replaceState(null, '', '/dashboard?scheda=r_bagno');
    render(<RoomSheetHost projectId={null} rooms={ROOMS} />);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
