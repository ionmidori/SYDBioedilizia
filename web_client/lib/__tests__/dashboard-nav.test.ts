import {
    DASHBOARD_NAV_ITEMS,
    MOBILE_SEGMENTED_TABS,
    countVisibleQuotes,
    hasActionableDraft,
    resolveDashboardBreadcrumb,
} from '@/lib/dashboard-nav';
import type { Quote, QuoteHistory, QuoteListItem } from '@/types/quote';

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

function makeListItem(overrides: Partial<QuoteListItem> = {}): QuoteListItem {
    return {
        project_id: 'chat-1',
        project_name: '',
        quote_number: 'PRV-2026-0001',
        status: 'sent',
        grand_total: 1200,
        item_count: 2,
        updated_at: '2026-11-28T10:00:00Z',
        pdf_available: true,
        ...overrides,
    };
}

describe('dashboard-nav', () => {
    it('defines canonical nav items and mobile segmented tabs without duplicates', () => {
        expect(DASHBOARD_NAV_ITEMS.map((i) => i.href)).toEqual([
            '/dashboard',
            '/dashboard/gallery',
            '/dashboard/quotes',
        ]);
        expect(MOBILE_SEGMENTED_TABS.map((i) => i.href)).toEqual([
            '/dashboard',
            '/dashboard/gallery',
            '/dashboard/quotes',
        ]);
    });

    it('resolves breadcrumbs for every dashboard route and optional gallery room', () => {
        expect(resolveDashboardBreadcrumb('/dashboard')).toEqual(['Area Clienti', 'Panoramica']);
        expect(resolveDashboardBreadcrumb('/dashboard/gallery')).toEqual(['Area Clienti', 'Media e Render']);
        expect(resolveDashboardBreadcrumb('/dashboard/gallery', 'Bagno')).toEqual([
            'Area Clienti',
            'Media e Render',
            'Bagno',
        ]);
        expect(resolveDashboardBreadcrumb('/dashboard/quotes')).toEqual(['Area Clienti', 'Preventivi']);
        expect(resolveDashboardBreadcrumb('/dashboard/profile')).toEqual(['Area Clienti', 'Profilo']);
    });

    it('counts visible quotes accurately and deduplicates the active house quote', () => {
        expect(countVisibleQuotes('chat-1', null, [])).toBe(0);
        expect(countVisibleQuotes('chat-1', makeQuote({ status: 'draft', items: [] }), [])).toBe(0);

        const draftWithItems = makeQuote({
            status: 'draft',
            items: [{ sku: 'A1', description: 'Demolizione', unit: 'mq', qty: 6, unit_price: 0, total: 0, manual_override: false }],
        });
        expect(countVisibleQuotes('chat-1', draftWithItems, [])).toBe(1);

        const sentHouse = makeQuote({ status: 'sent', project_id: 'chat-1' });
        const listed = [
            makeListItem({ project_id: 'chat-1', status: 'sent' }),
            makeListItem({ project_id: 'other-1', status: 'approved' }),
            makeListItem({ project_id: 'other-draft', status: 'draft' }),
        ];
        expect(countVisibleQuotes('chat-1', sentHouse, listed)).toBe(2);
    });

    it('detects actionable drafts from either house quote or in-progress revision', () => {
        expect(hasActionableDraft(null, null)).toBe(false);
        expect(hasActionableDraft(makeQuote({ status: 'draft', items: [] }), null)).toBe(false);
        expect(
            hasActionableDraft(
                makeQuote({
                    status: 'draft',
                    items: [{ sku: 'A1', description: 'Posa', unit: 'mq', qty: 4, unit_price: 0, total: 0, manual_override: false }],
                }),
                null,
            ),
        ).toBe(true);

        const historyDraft: QuoteHistory = {
            in_progress: { state: 'draft', items: [], rooms: [] },
            sent: [],
        };
        expect(hasActionableDraft(makeQuote({ status: 'sent' }), historyDraft)).toBe(true);

        const historyWithTeam: QuoteHistory = {
            in_progress: { state: 'with_team', items: [], rooms: [] },
            sent: [],
        };
        expect(hasActionableDraft(makeQuote({ status: 'sent' }), historyWithTeam)).toBe(false);
    });
});
