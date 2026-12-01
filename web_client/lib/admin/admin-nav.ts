/**
 * Canonical navigation configuration, breadcrumb resolver, and 48h SLA helpers
 * for SYD Control (`/admin`). Single source of truth across Desktop Sidebar,
 * Desktop Header, Mobile Header, Command Palette, Dashboard, and Quote Inbox.
 */
import type { StatusBadgeTone } from '@/components/ui/status-badge';

export type AdminNavGroupId = 'operations' | 'catalog';

export type AdminNavRouteId =
  | 'overview'
  | 'quotes'
  | 'testimonials'
  | 'price-book'
  | 'company'
  | 'portfolio'
  | 'gdpr';

export interface AdminNavItem {
  id: AdminNavRouteId;
  group: AdminNavGroupId;
  href: string;
  label: string;
  shortLabel: string;
  exact: boolean;
  keywords: readonly string[];
}

export interface AdminNavGroup {
  id: AdminNavGroupId;
  label: string;
  items: readonly AdminNavItem[];
}

export const ADMIN_SLA_HOURS = 48;
export const ADMIN_SLA_WARNING_HOURS = 24;

export const ADMIN_NAV_ITEMS: readonly AdminNavItem[] = [
  {
    id: 'overview',
    group: 'operations',
    href: '/admin',
    label: 'Panoramica',
    shortLabel: 'Panoramica',
    exact: true,
    keywords: ['dashboard', 'panoramica', 'kpi', 'statistiche', 'home'],
  },
  {
    id: 'quotes',
    group: 'operations',
    href: '/admin/quotes',
    label: 'Preventivi',
    shortLabel: 'Preventivi',
    exact: false,
    keywords: ['preventivi', 'dossier', 'coda', 'quotes', 'approvazione'],
  },
  {
    id: 'testimonials',
    group: 'operations',
    href: '/admin/testimonials',
    label: 'Recensioni',
    shortLabel: 'Recensioni',
    exact: false,
    keywords: ['recensioni', 'testimonials', 'moderazione', 'stelle'],
  },
  {
    id: 'price-book',
    group: 'catalog',
    href: '/admin/price-book',
    label: 'Listino prezzi',
    shortLabel: 'Listino',
    exact: false,
    keywords: ['listino', 'prezzi', 'sku', 'price book', 'tariffario'],
  },
  {
    id: 'company',
    group: 'catalog',
    href: '/admin/company',
    label: 'Società',
    shortLabel: 'Società',
    exact: false,
    keywords: ['società', 'azienda', 'piva', 'contatti', 'company'],
  },
  {
    id: 'portfolio',
    group: 'catalog',
    href: '/admin/portfolio',
    label: 'Portfolio',
    shortLabel: 'Portfolio',
    exact: false,
    keywords: ['portfolio', 'progetti', 'galleria', 'lavori'],
  },
  {
    id: 'gdpr',
    group: 'catalog',
    href: '/admin/gdpr',
    label: 'GDPR & Privacy',
    shortLabel: 'GDPR',
    exact: false,
    keywords: ['gdpr', 'privacy', 'cancellazione', 'retention', 'lifecycle'],
  },
] as const;

export const ADMIN_NAV_GROUPS: readonly AdminNavGroup[] = [
  {
    id: 'operations',
    label: 'Operazioni',
    items: ADMIN_NAV_ITEMS.filter((item) => item.group === 'operations'),
  },
  {
    id: 'catalog',
    label: 'Catalogo & Sistema',
    items: ADMIN_NAV_ITEMS.filter((item) => item.group === 'catalog'),
  },
] as const;

export const ADMIN_MOBILE_TABS: readonly AdminNavItem[] = ADMIN_NAV_ITEMS.filter(
  (item) => item.id === 'overview' || item.id === 'quotes',
);

export const ADMIN_SECONDARY_NAV_ITEMS: readonly AdminNavItem[] = ADMIN_NAV_ITEMS.filter(
  (item) => item.id === 'testimonials' || item.group === 'catalog',
);

export function isAdminRouteActive(pathname: string, href: string, exact: boolean): boolean {
  const normalized = pathname.replace(/\/+$/, '') || '/admin';
  return exact ? normalized === href : normalized === href || normalized.startsWith(`${href}/`);
}

export function resolveAdminBreadcrumb(pathname: string, quoteLabel?: string | null): string[] {
  const normalized = pathname.replace(/\/+$/, '') || '/admin';
  if (normalized === '/admin') {
    return ['SYD Control', 'Panoramica'];
  }
  if (normalized.startsWith('/admin/quotes/')) {
    return ['SYD Control', 'Preventivi', quoteLabel?.trim() || 'Dossier'];
  }
  const match = ADMIN_NAV_ITEMS.find((item) => !item.exact && isAdminRouteActive(normalized, item.href, false));
  if (match) {
    return ['SYD Control', match.label];
  }
  return ['SYD Control', 'Panoramica'];
}

export function computeAgeHours(iso: string | null | undefined, nowMs: number = Date.now()): number | null {
  if (!iso) return null;
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return null;
  return Math.max(0, Math.round(((nowMs - parsed) / 3_600_000) * 10) / 10);
}

export function getSlaBadge(ageHours: number | null): { label: string; tone: StatusBadgeTone } | null {
  if (ageHours === null || !Number.isFinite(ageHours) || ageHours < 0) return null;
  const rounded = Math.round(ageHours);
  if (ageHours >= ADMIN_SLA_HOURS) {
    return { label: `${rounded}h · SLA`, tone: 'danger' };
  }
  if (ageHours >= ADMIN_SLA_WARNING_HOURS) {
    return { label: `${rounded}h`, tone: 'warning' };
  }
  return { label: rounded < 1 ? '<1h' : `${rounded}h`, tone: 'info' };
}

export function formatAgeCompact(ageHours: number | null): string {
  if (ageHours === null || !Number.isFinite(ageHours) || ageHours < 0) return '—';
  const rounded = Math.round(ageHours);
  if (rounded < 1) return '<1h';
  if (rounded < 24) return `${rounded}h`;
  const days = Math.floor(rounded / 24);
  const rem = rounded % 24;
  return rem > 0 ? `${days}g ${rem}h` : `${days}g`;
}
