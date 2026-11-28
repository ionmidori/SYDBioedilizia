import { Bath, BedDouble, CookingPot, DoorOpen, House, Sofa, type LucideIcon } from 'lucide-react';
import type { RoomType } from '@/types/room';

/** Name of each room type, as the chips and the room sheet show it. */
export const ROOM_TYPE_LABELS: Record<RoomType, string> = {
    cucina: 'Cucina',
    soggiorno: 'Soggiorno',
    camera: 'Camera',
    bagno: 'Bagno',
    corridoio: 'Corridoio',
    altro: 'Altro',
};

/** Icon of each room type. */
export const ROOM_TYPE_ICONS: Record<RoomType, LucideIcon> = {
    cucina: CookingPot,
    soggiorno: Sofa,
    camera: BedDouble,
    bagno: Bath,
    corridoio: DoorOpen,
    altro: House,
};
