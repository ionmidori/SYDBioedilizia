import {
  ADMIN_MOBILE_TABS,
  ADMIN_NAV_GROUPS,
  ADMIN_NAV_ITEMS,
  ADMIN_SECONDARY_NAV_ITEMS,
  computeAgeHours,
  formatAgeCompact,
  getSlaBadge,
  isAdminRouteActive,
  resolveAdminBreadcrumb,
} from '../admin-nav';

describe('admin-nav canonical config and SLA helpers', () => {
  it('defines all 7 canonical admin routes across 2 logical groups and 2 mobile primary tabs (with Recensioni in secondary Menu)', () => {
    expect(ADMIN_NAV_GROUPS).toHaveLength(2);
    expect(ADMIN_NAV_ITEMS.map((item) => item.href)).toEqual([
      '/admin',
      '/admin/quotes',
      '/admin/testimonials',
      '/admin/price-book',
      '/admin/company',
      '/admin/portfolio',
      '/admin/gdpr',
    ]);
    expect(ADMIN_MOBILE_TABS.map((t) => t.href)).toEqual(['/admin', '/admin/quotes']);
    expect(ADMIN_SECONDARY_NAV_ITEMS.map((t) => t.href)).toEqual([
      '/admin/testimonials',
      '/admin/price-book',
      '/admin/company',
      '/admin/portfolio',
      '/admin/gdpr',
    ]);
  });

  it('matches active routes cleanly (exact for /admin, prefix for subsections)', () => {
    expect(isAdminRouteActive('/admin', '/admin', true)).toBe(true);
    expect(isAdminRouteActive('/admin/quotes', '/admin', true)).toBe(false);
    expect(isAdminRouteActive('/admin/quotes/proj-1', '/admin/quotes', false)).toBe(true);
    expect(isAdminRouteActive('/admin/quotes', '/admin/quotes', false)).toBe(true);
  });

  it('resolves breadcrumbs for root, sections, and quote dossier', () => {
    expect(resolveAdminBreadcrumb('/admin')).toEqual(['SYD Control', 'Panoramica']);
    expect(resolveAdminBreadcrumb('/admin/quotes')).toEqual(['SYD Control', 'Preventivi']);
    expect(resolveAdminBreadcrumb('/admin/quotes/proj-1', 'PRV-2026-0042')).toEqual([
      'SYD Control',
      'Preventivi',
      'PRV-2026-0042',
    ]);
    expect(resolveAdminBreadcrumb('/admin/quotes/proj-1')).toEqual(['SYD Control', 'Preventivi', 'Dossier']);
    expect(resolveAdminBreadcrumb('/admin/gdpr')).toEqual(['SYD Control', 'GDPR & Privacy']);
  });

  it('computes age hours and 48h SLA badges truthfully', () => {
    const now = Date.parse('2026-11-30T12:00:00Z');
    expect(computeAgeHours('2026-11-28T08:00:00Z', now)).toBe(52);
    expect(computeAgeHours(null, now)).toBeNull();
    expect(computeAgeHours('invalid-date', now)).toBeNull();

    expect(getSlaBadge(52)).toEqual({ label: '52h · SLA', tone: 'danger' });
    expect(getSlaBadge(48)).toEqual({ label: '48h · SLA', tone: 'danger' });
    expect(getSlaBadge(30)).toEqual({ label: '30h', tone: 'warning' });
    expect(getSlaBadge(6)).toEqual({ label: '6h', tone: 'info' });
    expect(getSlaBadge(0.4)).toEqual({ label: '<1h', tone: 'info' });
    expect(getSlaBadge(null)).toBeNull();

    expect(formatAgeCompact(52)).toBe('2g 4h');
    expect(formatAgeCompact(14.3)).toBe('14h');
    expect(formatAgeCompact(null)).toBe('—');
  });
});
