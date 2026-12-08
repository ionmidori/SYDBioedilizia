import type { Page, Route } from '@playwright/test';

import { test, expect } from './fixtures/authed-test';

/**
 * SYD Control (/admin) — Overview dashboard, SVG trend chart drill-down,
 * Quick-Peek Drawer, Cmd+K Command Palette, brand link to `/`, and Mobile 1
 * segmented navigation + zero horizontal overflow.
 */

const PID = 'proj-urgent-1';

interface DashboardFake {
  requestedRanges: string[];
  quoteSearches: string[];
  claimedProjects: string[];
}

function makeKpis(range: string) {
  return {
    range,
    by_status: { draft: 2, pending_review: 3, in_review: 1, approved: 4, sent: 3, rejected: 1 },
    pending_value: 28500,
    pending_truncated: false,
    approved_value: range === '7d' ? 14200 : 42600,
    median_response_hours: 16.5,
    conversion_rate: 63.6,
    sla_breaches_48h: 1,
    period_truncated: false,
    funnel: { drafts: 2, submitted: 11, approved: 7, sent: 3, rejected: 1 },
    series:
      range === '7d'
        ? [
            { bucket_start: '2026-11-24', label: '24 Nov', submitted_count: 2, approved_count: 1, approved_value: 6200 },
            { bucket_start: '2026-11-25', label: '25 Nov', submitted_count: 3, approved_count: 2, approved_value: 8000 },
          ]
        : [
            { bucket_start: '2026-11-09', label: '09 Nov', submitted_count: 4, approved_count: 2, approved_value: 16400 },
            { bucket_start: '2026-11-16', label: '16 Nov', submitted_count: 5, approved_count: 3, approved_value: 26200 },
          ],
    weekly_approvals: [{ week_start: '2026-11-16', approvals: 3 }],
    recent_approvals: [
      {
        project_id: 'proj-app-1',
        quote_number: 'PRV-2026-0041',
        client_display_name: 'Marco Blu',
        grand_total: 12400,
        approved_at: '2026-11-29T11:00:00Z',
      },
    ],
    room_distribution: [
      { room_type: 'Bagno', count: 5 },
      { room_type: 'Cucina', count: 3 },
    ],
    media_activity: { photos: 14, renders: 5, videos: 1, links: 0 },
    priority_queue: [
      {
        project_id: PID,
        quote_number: 'PRV-2026-0042',
        client_display_name: 'Elena Conti',
        status: 'pending_review',
        grand_total: 15400,
        age_hours: 54.0,
        sla_breached: true,
        has_followup: true,
        locked_by: null,
        room_summary: 'Bagno principale, Cucina',
      },
    ],
    delivery_issues_count: 0,
    gdpr_health: {
      incomplete_erasure_jobs: 0,
      last_lifecycle_run_at: '2026-11-30T03:00:00Z',
      last_lifecycle_status: 'ok',
    },
    testimonials: { pending: 2, approved: 8, rejected: 1 },
    generated_at: '2026-11-30T08:00:00Z',
  };
}

async function installDashboardFake(page: Page): Promise<DashboardFake> {
  const state: DashboardFake = {
    requestedRanges: [],
    quoteSearches: [],
    claimedProjects: [],
  };

  const json = (route: Route, status: number, body: unknown) =>
    route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

  await page.route('**/api/py/admin/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace('/api/py/admin', '');
    const method = request.method();

    if (path === '/me') {
      return json(route, 200, { uid: 'admin-uid', email: 'admin@syd.test', role: 'admin', mfa: true });
    }
    if (path === '/kpis' && method === 'GET') {
      const range = url.searchParams.get('range') ?? '30d';
      state.requestedRanges.push(range);
      return json(route, 200, makeKpis(range));
    }
    if (path === '/quotes' && method === 'GET') {
      const q = url.searchParams.get('q');
      if (q) state.quoteSearches.push(q);
      return json(route, 200, {
        items: [
          {
            project_id: PID,
            quote_number: 'PRV-2026-0042',
            client_display_name: 'Elena Conti',
            client_email: 'elena@example.it',
            client_is_guest: false,
            status: 'pending_review',
            delivery_status: 'none',
            grand_total: 15400,
            item_count: 4,
            channel: 'chat',
            summary: 'Ristrutturazione bagno e cucina',
            thumbnail_media_id: null,
            locked_by: null,
            created_at: '2026-11-27T08:00:00Z',
            updated_at: '2026-11-29T10:00:00Z',
          },
        ],
        next_cursor: null,
      });
    }
    if (path === `/quotes/${PID}` && method === 'GET') {
      return json(route, 200, {
        project_id: PID,
        project_name: 'Casa Conti',
        etag: '"v2"',
        client_live: null,
        client_profile_changed: false,
        media: [{ media_id: 'm1', kind: 'input_photo', label: 'Bagno stato attuale', url: null }],
        revisions: [{ version: 2, actor_kind: 'ai', created_at: '2026-11-28T10:00:00Z', change_count: 4 }],
        deliveries: [],
        archived_rooms: [],
        proposal: null,
        quote: {
          doc_type: 'quote',
          project_id: PID,
          user_id: 'client-2',
          quote_number: 'PRV-2026-0042',
          status: 'pending_review',
          delivery_status: 'none',
          version: 2,
          items: [
            {
              sku: 'BAG-001',
              description: 'Rifacimento bagno',
              unit: 'corpo',
              qty: 1,
              unit_price: 12622.95,
              total: 12622.95,
              manual_override: false,
            },
          ],
          rooms: [{ room_id: 'r1', room_label: 'Bagno principale', room_type: 'bagno', room_subtotal: 12622.95 }],
          financials: { subtotal: 12622.95, vat_rate: 0.22, vat_amount: 2777.05, grand_total: 15400 },
          media: [],
          search_keys: [],
          request: { summary: 'Ristrutturazione completa bagno e cucina', channel: 'chat' },
          client_snapshot: { uid: 'client-2', display_name: 'Elena Conti', email: 'elena@example.it', is_guest: false },
          created_at: '2026-11-27T08:00:00Z',
          updated_at: '2026-11-29T10:00:00Z',
        },
      });
    }
    if (path === `/quotes/${PID}/claim` && method === 'POST') {
      state.claimedProjects.push(PID);
      return json(route, 200, { project_id: PID, status: 'in_review', version: 2, etag: '"v2"' });
    }
    if (path === '/testimonials' && method === 'GET') {
      return json(route, 200, { items: [], stats: { pending: 2, approved: 8, rejected: 1 } });
    }
    if (path === '/price-book' && method === 'GET') {
      return json(route, 200, { etag: '"v1"', version: 1, source: 'seed', items: [] });
    }
    if (path === '/gdpr/status' && method === 'GET') {
      return json(route, 200, {
        phases: [{ phase: 1, months_inactive: 12, action: 'Email di avviso inattività' }],
        scheduler_secret_configured: true,
        erasure_jobs: { running: 0, failed: 0, completed: 4 },
        last_run: null,
      });
    }
    return json(route, 404, { error_code: 'NOT_MOCKED', message: `${method} ${path}` });
  });

  return state;
}

test.describe('SYD Control — dashboard, command palette & mobile shell', () => {
  test('desktop: KPIs, range switch, chart toggle & drill-down, Quick-Peek drawer, and brand link to /', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const fake = await installDashboardFake(page);

    await page.goto('/admin', { waitUntil: 'load' });
    await expect(page.getByTestId('kpi-to-work')).toHaveText('4');
    await expect(page.getByTestId('kpi-pending-value')).toContainText('28.500');
    await expect(page.getByTestId('kpi-conversion')).toContainText('63,6%');

    // Switch range 30g -> 7g
    await page.getByRole('button', { name: '7g' }).click();
    await expect(page).toHaveURL(/range=7d/);
    // The URL changes before the refetch goes out: poll instead of reading once.
    await expect.poll(() => fake.requestedRanges).toContain('7d');

    // Open Quick-Peek Drawer from priority queue
    await page.getByRole('button', { name: /Anteprima PRV-2026-0042/i }).click();
    await expect(page.getByRole('link', { name: /Apri Dossier completo/i })).toBeVisible();
    await page.keyboard.press('Escape');

    // Toggle chart metric & click bar to drill down to /admin/quotes?status=approved
    await page.getByRole('button', { name: 'Volume' }).click();
    await page.getByRole('button', { name: /25 Nov/i }).click();
    await expect(page).toHaveURL(/\/admin\/quotes\?status=approved/);

    // Brand link navigates to homepage `/`
    await page.getByRole('link', { name: 'SYD Control — Torna al sito principale' }).first().click();
    await expect(page).toHaveURL(/\/$/);
  });

  test('command palette opens on Ctrl+K, jumps to GDPR, and searches quotes', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const fake = await installDashboardFake(page);

    await page.goto('/admin', { waitUntil: 'load' });
    await expect(page.getByTestId('kpi-dashboard')).toBeVisible();

    await page.keyboard.press('Control+k');
    const input = page.getByRole('combobox', { name: /Cerca sezione o preventivo/i });
    await expect(input).toBeVisible();
    await input.fill('gdpr');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/admin\/gdpr$/);

    await page.keyboard.press('Control+k');
    const searchInput = page.getByRole('combobox', { name: /Cerca sezione o preventivo/i });
    await searchInput.fill('PRV-2026-0042');
    await expect(page.getByRole('option', { name: /PRV-2026-0042/i })).toBeVisible();
    expect(fake.quoteSearches).toContain('PRV-2026-0042');
  });

  test('mobile (390px): segmented control, menu dropdown, brand link, and zero horizontal overflow', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await installDashboardFake(page);

    await page.goto('/admin', { waitUntil: 'load' });
    await expect(page.getByTestId('kpi-dashboard')).toBeVisible();

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);

    const seg = page.getByRole('navigation', { name: 'Sezioni principali mobile' });
    await seg.getByRole('link', { name: /Preventivi/i }).click();
    await expect(page).toHaveURL(/\/admin\/quotes$/);

    await page.getByRole('button', { name: /Menu/i }).click();
    await page.getByRole('menuitem', { name: /Recensioni/i }).click();
    await expect(page).toHaveURL(/\/admin\/testimonials$/);

    await page.getByRole('button', { name: /Menu/i }).click();
    await page.getByRole('menuitem', { name: /Listino prezzi/i }).click();
    await expect(page).toHaveURL(/\/admin\/price-book$/);
  });
});
