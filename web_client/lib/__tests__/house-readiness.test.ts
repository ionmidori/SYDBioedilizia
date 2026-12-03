import {
    MEDIA_CATEGORY_META,
    QUOTE_STATUS_META,
    computeMediaDistribution,
    computeRoomReadiness,
    getQuoteStatusMeta,
    sortRoomReadiness,
} from '@/lib/house-readiness';
import type { RoomChip } from '@/hooks/useProjectRooms';
import type { MediaAsset } from '@/lib/media-utils';
import type { Quote } from '@/types/quote';

function makeAsset(id: string, type: MediaAsset['type'], roomId: string | null = null): MediaAsset {
    return {
        id,
        type,
        url: `https://storage.googleapis.com/bucket/${id}.jpg`,
        title: id,
        timestamp: '2026-11-28T10:00:00Z',
        metadata: { roomId },
    };
}

function makeQuote(overrides: Partial<Quote> = {}): Quote {
    return {
        doc_type: 'quote',
        project_id: 'chat-1',
        user_id: 'user-1',
        status: 'draft',
        delivery_status: 'none',
        items: [],
        rooms: [],
        financials: { subtotal: 0, vat_rate: 0.22, vat_amount: 0, grand_total: 0 },
        media: [],
        search_keys: [],
        version: 1,
        ...overrides,
    };
}

describe('house-readiness', () => {
    it('handles empty account safely with zero rooms, assets, and null quote', () => {
        expect(computeRoomReadiness([], [], null)).toEqual([]);
        expect(computeMediaDistribution([])).toEqual([]);
    });

    it('computes deterministic 4-signal readiness (25% each) and Italian missing signals', () => {
        const rooms: RoomChip[] = [
            { room_id: 'bagno', label: 'Bagno', room_type: 'bagno', floor_mq: 6, open_questions: [] },
            { room_id: 'cucina', label: 'Cucina', room_type: 'cucina', floor_mq: null, open_questions: ['Tipo piano?'] },
            { room_id: 'camera', label: 'Camera', room_type: 'camera' },
        ];
        const assets: MediaAsset[] = [
            makeAsset('f1', 'image', 'bagno'),
            makeAsset('f2', 'render', 'bagno'),
            makeAsset('f3', 'image', 'cucina'),
        ];
        const quote = makeQuote({
            rooms: [
                { room_id: 'bagno', room_label: 'Bagno', room_type: 'bagno', floor_mq: 6, room_subtotal: 0 },
                { room_id: 'camera', room_label: 'Camera', room_type: 'camera', floor_mq: 16, room_subtotal: 0 },
            ],
            items: [
                { sku: 'B1', description: 'Piastrelle', unit: 'mq', qty: 6, unit_price: 0, total: 0, manual_override: false, room_id: 'bagno' },
            ],
        });

        const result = computeRoomReadiness(rooms, assets, quote);

        // Bagno: floor_mq(6) + media(2) + works(1) + 0 open_questions = 100%
        expect(result[0]).toMatchObject({
            room_id: 'bagno',
            floor_mq: 6,
            mediaCount: 2,
            workCount: 1,
            openQuestionsCount: 0,
            readinessPercent: 100,
            missingSignals: [],
        });

        // Cucina: no floor_mq + media(1) + no works + 1 open_question = 25%
        expect(result[1]).toMatchObject({
            room_id: 'cucina',
            floor_mq: null,
            mediaCount: 1,
            workCount: 0,
            openQuestionsCount: 1,
            readinessPercent: 25,
            missingSignals: ['misure', 'lavorazioni', 'domande aperte'],
        });

        // Camera: floor_mq fallback from quote.rooms (16) + 0 open_questions = 50%
        expect(result[2]).toMatchObject({
            room_id: 'camera',
            floor_mq: 16,
            mediaCount: 0,
            workCount: 0,
            openQuestionsCount: 0,
            readinessPercent: 50,
            missingSignals: ['media', 'lavorazioni'],
        });
    });

    it('sorts room readiness cleanly by default, readiness, media, and works', () => {
        const rooms: RoomChip[] = [
            { room_id: 'r1', label: 'A', room_type: 'altro', floor_mq: null, open_questions: ['q'] },
            { room_id: 'r2', label: 'B', room_type: 'bagno', floor_mq: 8, open_questions: [] },
            { room_id: 'r3', label: 'C', room_type: 'cucina', floor_mq: 12, open_questions: [] },
        ];
        const assets: MediaAsset[] = [
            makeAsset('1', 'image', 'r1'),
            makeAsset('2', 'image', 'r1'),
            makeAsset('3', 'image', 'r3'),
        ];
        const quote = makeQuote({
            items: [
                { sku: '1', description: 'a', unit: 'mq', qty: 1, unit_price: 0, total: 0, manual_override: false, room_id: 'r2' },
                { sku: '2', description: 'b', unit: 'mq', qty: 1, unit_price: 0, total: 0, manual_override: false, room_id: 'r2' },
                { sku: '3', description: 'c', unit: 'mq', qty: 1, unit_price: 0, total: 0, manual_override: false, room_id: 'r3' },
            ],
        });

        const base = computeRoomReadiness(rooms, assets, quote);
        expect(sortRoomReadiness(base, 'default').map((r) => r.room_id)).toEqual(['r1', 'r2', 'r3']);
        expect(sortRoomReadiness(base, 'readiness').map((r) => r.room_id)).toEqual(['r3', 'r2', 'r1']);
        expect(sortRoomReadiness(base, 'media').map((r) => r.room_id)).toEqual(['r1', 'r3', 'r2']);
        expect(sortRoomReadiness(base, 'works').map((r) => r.room_id)).toEqual(['r2', 'r3', 'r1']);
    });

    it('computes media distribution with only non-zero slices summing to 100%', () => {
        const assets: MediaAsset[] = [
            makeAsset('1', 'image'),
            makeAsset('2', 'image'),
            makeAsset('3', 'render'),
            makeAsset('4', 'video'),
            makeAsset('5', 'quote'),
        ];
        const slices = computeMediaDistribution(assets);
        expect(slices.map((s) => ({ type: s.type, count: s.count }))).toEqual([
            { type: 'image', count: 2 },
            { type: 'render', count: 1 },
            { type: 'video', count: 1 },
            { type: 'quote', count: 1 },
        ]);
        const totalPercent = slices.reduce((sum, s) => sum + s.percent, 0);
        expect(totalPercent).toBe(100);
        expect(MEDIA_CATEGORY_META.render.label).toBe('Render 3D');
    });

    it('maps every quote status and null/undefined cleanly to Italian label and semantic StatusTone', () => {
        expect(getQuoteStatusMeta(null)).toEqual({ label: 'Da iniziare', tone: 'info' });
        expect(getQuoteStatusMeta(undefined)).toEqual({ label: 'Da iniziare', tone: 'info' });
        expect(getQuoteStatusMeta('draft')).toEqual(QUOTE_STATUS_META.draft);
        expect(getQuoteStatusMeta('draft')).toEqual({ label: 'Bozza pronta', tone: 'warning' });
        expect(getQuoteStatusMeta('pending_review')).toEqual({ label: 'Inviato a SYD', tone: 'warning' });
        expect(getQuoteStatusMeta('in_review')).toEqual({ label: 'In lavorazione', tone: 'warning' });
        expect(getQuoteStatusMeta('approved')).toEqual({ label: 'Approvato', tone: 'success' });
        expect(getQuoteStatusMeta('sent')).toEqual({ label: 'Inviato', tone: 'success' });
        expect(getQuoteStatusMeta('rejected')).toEqual({ label: 'Non approvato', tone: 'danger' });
    });

    it('never shows the same badge for a request sent to SYD and a quote the client received', () => {
        expect(getQuoteStatusMeta('pending_review').label).not.toBe(getQuoteStatusMeta('sent').label);
    });
});
