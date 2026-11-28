import { useQuery } from '@tanstack/react-query';
import { roomsApi } from '@/lib/rooms-api';
import { CONFIRMATIONS_QUERY_KEY } from './use-confirmations';

/**
 * The sheet of one room (card-recap flow, PR C): `null` room, nothing asked. Its key lives under
 * the card's (`['confirmations', projectId]`): whatever reads the card again (a confirmation, a
 * chat turn) reads the sheet again too.
 */
export function useRoomSheet(projectId: string | null, roomId: string | null) {
  return useQuery({
    queryKey: [...CONFIRMATIONS_QUERY_KEY, projectId, 'room-sheet', roomId],
    queryFn: () => roomsApi.getRoomSheet(projectId!, roomId!),
    enabled: projectId !== null && roomId !== null,
    staleTime: 30 * 1000,
    refetchOnWindowFocus: true,
  });
}
