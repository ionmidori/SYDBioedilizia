import React from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useRoomSheet } from '../use-room-sheet';
import { useConfirmationMutation } from '../use-confirmations';
import { roomsApi } from '@/lib/rooms-api';
import { confirmationsApi } from '@/lib/confirmations-api';

jest.mock('@/lib/rooms-api', () => ({ roomsApi: { getRoomSheet: jest.fn() } }));
jest.mock('@/lib/confirmations-api', () => ({ confirmationsApi: { getState: jest.fn(), confirm: jest.fn() } }));
const getRoomSheet = roomsApi.getRoomSheet as jest.Mock;
const confirm = confirmationsApi.confirm as jest.Mock;

function wrapperWith(client: QueryClient) {
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}
const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

beforeEach(() => {
  getRoomSheet.mockReset();
  confirm.mockReset();
});

describe('useRoomSheet', () => {
  it('asks for nothing without a room', () => {
    renderHook(() => useRoomSheet('chat-1', null), { wrapper: wrapperWith(newClient()) });
    expect(getRoomSheet).not.toHaveBeenCalled();
  });

  it('reads the sheet of the room', async () => {
    getRoomSheet.mockResolvedValue({ works: [] });
    const { result } = renderHook(() => useRoomSheet('chat-1', 'bagno1'), { wrapper: wrapperWith(newClient()) });

    await waitFor(() => expect(result.current.data).toEqual({ works: [] }));
    expect(getRoomSheet).toHaveBeenCalledWith('chat-1', 'bagno1');
  });

  it('is read again when a section of the card is confirmed', async () => {
    getRoomSheet.mockResolvedValue({ works: [] });
    confirm.mockResolvedValue({ recalculated: true, blocked_sections: [], state: {} });
    const client = newClient();
    const { result } = renderHook(
      () => ({ sheet: useRoomSheet('chat-1', 'bagno1'), mutation: useConfirmationMutation('chat-1') }),
      { wrapper: wrapperWith(client) },
    );
    await waitFor(() => expect(result.current.sheet.isSuccess).toBe(true));

    await act(() => result.current.mutation.mutateAsync({ sectionKey: 'bagno1', update: { measures: [], element_choices: [] } }));

    await waitFor(() => expect(getRoomSheet).toHaveBeenCalledTimes(2));
  });
});
