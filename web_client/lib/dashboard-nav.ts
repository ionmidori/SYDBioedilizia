import type { Quote, QuoteHistory, QuoteListItem } from '@/types/quote';

export type DashboardRouteId = 'overview' | 'gallery' | 'quotes';

export interface DashboardNavItem {
    id: DashboardRouteId;
    href: string;
    label: string;
    shortLabel: string;
}

/** Single source of truth for primary desktop sidebar navigation. */
export const DASHBOARD_NAV_ITEMS: readonly DashboardNavItem[] = [
    { id: 'overview', href: '/dashboard', label: 'Panoramica', shortLabel: 'Panoramica' },
    { id: 'gallery', href: '/dashboard/gallery', label: 'Media e Render', shortLabel: 'Media' },
    { id: 'quotes', href: '/dashboard/quotes', label: 'Preventivi', shortLabel: 'Preventivi' },
] as const;

/** Single source of truth for Mobile 3 top segmented control. */
export const MOBILE_SEGMENTED_TABS: readonly DashboardNavItem[] = DASHBOARD_NAV_ITEMS;

const ROUTE_BREADCRUMB_LABELS: Record<string, string> = {
    '/dashboard': 'Panoramica',
    '/dashboard/gallery': 'Media e Render',
    '/dashboard/quotes': 'Preventivi',
    '/dashboard/profile': 'Profilo',
};

/**
 * Resolves the desktop breadcrumb trail for any dashboard route, optionally
 * appending the active room filter label on `/dashboard/gallery`.
 */
export function resolveDashboardBreadcrumb(
    pathname: string,
    roomLabel?: string | null,
): readonly string[] {
    const normalized = pathname.replace(/\/+$/, '') || '/dashboard';
    const section = ROUTE_BREADCRUMB_LABELS[normalized] ?? 'Panoramica';
    if (normalized === '/dashboard/gallery' && roomLabel && roomLabel.trim().length > 0) {
        return ['Area Clienti', section, roomLabel.trim()];
    }
    return ['Area Clienti', section];
}

/**
 * Counts unique visible quotes for sidebar and mobile segmented badges:
 * - 1 if the active house quote is non-draft or is a draft with >= 1 item
 * - + distinct non-draft quotes from `quotes` whose `project_id !== chatId`
 */
export function countVisibleQuotes(
    chatId: string | null,
    houseQuote: Quote | null | undefined,
    quotes: readonly QuoteListItem[],
): number {
    const hasHouseQuote = Boolean(
        houseQuote && (houseQuote.status !== 'draft' || houseQuote.items.length > 0),
    );
    const otherVisible = quotes.filter(
        (q) => q.status !== 'draft' && (chatId === null || q.project_id !== chatId),
    ).length;

    return (hasHouseQuote ? 1 : 0) + otherVisible;
}

/**
 * True when the user has a draft (initial or new revision) ready to submit to the team.
 */
export function hasActionableDraft(
    houseQuote: Quote | null | undefined,
    history: QuoteHistory | null | undefined,
): boolean {
    if (houseQuote && houseQuote.status === 'draft' && houseQuote.items.length > 0) {
        return true;
    }
    return history?.in_progress?.state === 'draft';
}
