import type { RoomChip } from '@/hooks/useProjectRooms';
import type { StatusTone } from '@/lib/brand/tokens.generated';
import type { MediaAsset } from '@/lib/media-utils';
import type { Quote } from '@/types/quote';

export type MediaCategoryType = MediaAsset['type'];

export interface MediaCategoryMeta {
    type: MediaCategoryType;
    label: string;
    barClass: string;
    dotClass: string;
}

export const MEDIA_CATEGORY_ORDER: readonly MediaCategoryType[] = [
    'image',
    'render',
    'video',
    'quote',
] as const;

export const MEDIA_CATEGORY_META: Record<MediaCategoryType, MediaCategoryMeta> = {
    image: {
        type: 'image',
        label: 'Foto',
        barClass: 'bg-primary',
        dotClass: 'bg-primary',
    },
    render: {
        type: 'render',
        label: 'Render 3D',
        barClass: 'bg-accent',
        dotClass: 'bg-accent',
    },
    video: {
        type: 'video',
        label: 'Video',
        barClass: 'bg-info',
        dotClass: 'bg-info',
    },
    quote: {
        type: 'quote',
        label: 'Documenti',
        barClass: 'bg-ink-subtle',
        dotClass: 'bg-ink-subtle',
    },
};

export interface MediaCategorySlice {
    type: MediaCategoryType;
    label: string;
    count: number;
    percent: number;
    barClass: string;
    dotClass: string;
}

export interface QuoteStatusMeta {
    label: string;
    tone: StatusTone;
}

export const QUOTE_STATUS_META: Record<string, QuoteStatusMeta> = {
    draft: { label: 'Bozza pronta', tone: 'warning' },
    pending_review: { label: 'Inviato a SYD', tone: 'warning' },
    in_review: { label: 'In lavorazione', tone: 'warning' },
    approved: { label: 'Approvato', tone: 'success' },
    sent: { label: 'Inviato', tone: 'success' },
    rejected: { label: 'Non approvato', tone: 'danger' },
};

const EMPTY_QUOTE_STATUS_META: QuoteStatusMeta = { label: 'Da iniziare', tone: 'info' };

export function getQuoteStatusMeta(status: string | null | undefined): QuoteStatusMeta {
    if (!status || !Object.hasOwn(QUOTE_STATUS_META, status)) return EMPTY_QUOTE_STATUS_META;
    return QUOTE_STATUS_META[status];
}

export interface RoomReadiness {
    room_id: string;
    label: string;
    room_type: RoomChip['room_type'];
    floor_mq: number | null;
    mediaCount: number;
    workCount: number;
    openQuestionsCount: number;
    readinessPercent: 0 | 25 | 50 | 75 | 100;
    missingSignals: string[];
}

export type RoomSortKey = 'default' | 'readiness' | 'media' | 'works';

/**
 * Deterministic 4-signal readiness per room (25% each):
 * 1. Known floor surface (`floor_mq > 0`, from room chip or `quote.rooms`)
 * 2. At least one uploaded media asset for the room
 * 3. At least one quote work item assigned to the room
 * 4. Zero open questions remaining in the room brief
 */
export function computeRoomReadiness(
    rooms: readonly RoomChip[],
    assets: readonly MediaAsset[],
    quote: Quote | null | undefined,
): RoomReadiness[] {
    if (rooms.length === 0) return [];

    const quoteRoomMq = new Map<string, number>();
    for (const qr of quote?.rooms ?? []) {
        if (typeof qr.floor_mq === 'number' && qr.floor_mq > 0) {
            quoteRoomMq.set(qr.room_id, qr.floor_mq);
        }
    }

    const mediaCounts = new Map<string, number>();
    for (const asset of assets) {
        const roomId = asset.metadata?.roomId;
        if (roomId) {
            mediaCounts.set(roomId, (mediaCounts.get(roomId) ?? 0) + 1);
        }
    }

    const workCounts = new Map<string, number>();
    for (const item of quote?.items ?? []) {
        if (item.room_id) {
            workCounts.set(item.room_id, (workCounts.get(item.room_id) ?? 0) + 1);
        }
    }

    return rooms.map((room) => {
        const chipMq = typeof room.floor_mq === 'number' && room.floor_mq > 0 ? room.floor_mq : null;
        const floor_mq = chipMq ?? quoteRoomMq.get(room.room_id) ?? null;
        const mediaCount = mediaCounts.get(room.room_id) ?? 0;
        const workCount = workCounts.get(room.room_id) ?? 0;
        const openQuestionsCount = room.open_questions?.length ?? 0;

        const missingSignals: string[] = [];
        let score = 0;

        if (floor_mq !== null) score += 25;
        else missingSignals.push('misure');

        if (mediaCount >= 1) score += 25;
        else missingSignals.push('media');

        if (workCount >= 1) score += 25;
        else missingSignals.push('lavorazioni');

        if (openQuestionsCount === 0) score += 25;
        else missingSignals.push('domande aperte');

        return {
            room_id: room.room_id,
            label: room.label,
            room_type: room.room_type,
            floor_mq,
            mediaCount,
            workCount,
            openQuestionsCount,
            readinessPercent: score as RoomReadiness['readinessPercent'],
            missingSignals,
        };
    });
}

export function sortRoomReadiness(
    items: readonly RoomReadiness[],
    by: RoomSortKey,
): RoomReadiness[] {
    if (by === 'default') return [...items];
    return [...items].sort((a, b) => {
        if (by === 'readiness') return b.readinessPercent - a.readinessPercent;
        if (by === 'media') return b.mediaCount - a.mediaCount;
        return b.workCount - a.workCount;
    });
}

/**
 * Computes non-zero media category distribution slices whose rounded percentages
 * always sum cleanly to 100.
 */
export function computeMediaDistribution(assets: readonly MediaAsset[]): MediaCategorySlice[] {
    const total = assets.length;
    if (total === 0) return [];

    const counts: Record<MediaCategoryType, number> = {
        image: 0,
        render: 0,
        video: 0,
        quote: 0,
    };

    for (const asset of assets) {
        if (Object.hasOwn(counts, asset.type)) {
            counts[asset.type] += 1;
        }
    }

    const slices: MediaCategorySlice[] = [];
    for (const type of MEDIA_CATEGORY_ORDER) {
        const count = counts[type];
        if (count === 0) continue;
        const meta = MEDIA_CATEGORY_META[type];
        slices.push({
            type,
            label: meta.label,
            count,
            percent: Math.round((count / total) * 100),
            barClass: meta.barClass,
            dotClass: meta.dotClass,
        });
    }

    if (slices.length > 0) {
        const sum = slices.reduce((acc, s) => acc + s.percent, 0);
        const diff = 100 - sum;
        if (diff !== 0) {
            let largestIdx = 0;
            for (let i = 1; i < slices.length; i += 1) {
                if (slices[i].count > slices[largestIdx].count) largestIdx = i;
            }
            slices[largestIdx] = {
                ...slices[largestIdx],
                percent: Math.max(1, slices[largestIdx].percent + diff),
            };
        }
    }

    return slices;
}
