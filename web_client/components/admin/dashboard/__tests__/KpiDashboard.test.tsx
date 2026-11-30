import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';

import { AdminShellProvider, useAdminShell } from '@/components/admin/AdminShellContext';
import { KpiDashboard, summarize } from '../KpiDashboard';
import { useAdminKpis } from '@/hooks/admin/use-admin';
import type { AdminKpis } from '@/types/admin-content';

const replace = jest.fn();
const push = jest.fn();
let currentRangeParam: string | null = null;

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace, push }),
  usePathname: () => '/admin',
  useSearchParams: () => new URLSearchParams(currentRangeParam ? `range=${currentRangeParam}` : ''),
}));
jest.mock('@/hooks/admin/use-admin');
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const mockKpis = useAdminKpis as jest.MockedFunction<typeof useAdminKpis>;

const SERIES = [
  { bucket_start: '2026-10-05', label: '05 Ott', submitted_count: 3, approved_count: 2, approved_value: 14000 },
  { bucket_start: '2026-10-12', label: '12 Ott', submitted_count: 4, approved_count: 3, approved_value: 22500 },
];

function kpis(overrides: Partial<AdminKpis> = {}): AdminKpis {
  return {
    by_status: { draft: 2, pending_review: 3, in_review: 1, approved: 2, sent: 4, rejected: 5 },
    pending_value: 12345.5,
    pending_truncated: false,
    weekly_approvals: [{ week_start: '2026-10-12', approvals: 3 }],
    recent_approvals: [
      { project_id: 'p1', quote_number: 'PRV-2026-0004', client_display_name: 'Mario Rossi', grand_total: 488 },
    ],
    testimonials: { pending: 2, approved: 7, rejected: 1 },
    generated_at: '2026-10-14T12:00:00Z',
    range: '30d',
    approved_value: 36500,
    median_response_hours: 18.5,
    conversion_rate: 62.5,
    sla_breaches_48h: 1,
    period_truncated: false,
    funnel: { drafts: 2, submitted: 8, approved: 5, sent: 4, rejected: 1 },
    series: SERIES,
    room_distribution: [{ room_type: 'Bagno', count: 4 }],
    media_activity: { photos: 9, renders: 3, videos: 1, links: 0 },
    priority_queue: [
      {
        project_id: 'q-urgent',
        quote_number: 'PRV-2026-0099',
        client_display_name: 'Luca Neri',
        status: 'pending_review',
        grand_total: 7800,
        age_hours: 53.2,
        sla_breached: true,
        has_followup: true,
        locked_by: null,
        room_summary: 'Bagno, Cucina',
      },
    ],
    delivery_issues_count: 1,
    gdpr_health: {
      incomplete_erasure_jobs: 0,
      last_lifecycle_run_at: '2026-10-14T03:00:00Z',
      last_lifecycle_status: 'ok',
    },
    ...overrides,
  };
}

function load(data: AdminKpis, extra: Record<string, unknown> = {}) {
  mockKpis.mockReturnValue({
    isPending: false,
    isError: false,
    isFetching: false,
    data,
    refetch: jest.fn(),
    ...extra,
  } as unknown as ReturnType<typeof useAdminKpis>);
}

function QuickPeekProbe() {
  const { quickPeekProjectId } = useAdminShell();
  return <span data-testid="quick-peek-probe">{quickPeekProjectId ?? 'none'}</span>;
}

describe('summarize', () => {
  it('folds statuses cleanly', () => {
    expect(summarize(kpis())).toEqual({ toWork: 4, approved: 6, rejected: 5, drafts: 2, sent: 4 });
    expect(summarize(kpis({ by_status: {} }))).toEqual({ toWork: 0, approved: 0, rejected: 0, drafts: 0, sent: 0 });
  });
});

describe('KpiDashboard', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    currentRangeParam = null;
  });

  it('renders structural Skeleton while loading (zero Loader2 spinner)', () => {
    mockKpis.mockReturnValue({ isPending: true } as unknown as ReturnType<typeof useAdminKpis>);
    render(<KpiDashboard />);
    expect(screen.getByRole('status', { name: 'Caricamento' })).toBeInTheDocument();
    expect(screen.getByTestId('dashboard-skeleton')).toBeInTheDocument();
  });

  it('syncs period range selector with ?range= URL param and refetches', () => {
    currentRangeParam = '7d';
    load(kpis({ range: '7d' }));
    render(<KpiDashboard />);

    expect(mockKpis).toHaveBeenCalledWith('7d');
    const btn7 = screen.getByRole('button', { name: '7g' });
    const btn90 = screen.getByRole('button', { name: '90g' });
    expect(btn7).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(btn90);
    expect(replace).toHaveBeenCalledWith('/admin?range=90d', { scroll: false });
  });

  it('renders 4 KPI cards with SLA >48h alert, honest nulls, priority queue quick-peek, and system health', () => {
    load(kpis());
    render(
      <AdminShellProvider>
        <KpiDashboard />
        <QuickPeekProbe />
      </AdminShellProvider>,
    );

    expect(screen.getByRole('list', { name: 'Indicatori' }).querySelectorAll(':scope > li')).toHaveLength(4);
    expect(screen.getByTestId('kpi-to-work')).toHaveTextContent('4');
    expect(screen.getByText(/1 oltre 48h/i)).toBeInTheDocument();
    expect(screen.getByTestId('kpi-pending-value')).toHaveTextContent('12.345,50');
    expect(screen.getByTestId('kpi-response-time')).toHaveTextContent('19h');
    expect(screen.getByTestId('kpi-conversion')).toHaveTextContent('62,5%');
    expect(screen.getByTestId('kpi-approved')).toHaveTextContent('6');
    expect(screen.getByTestId('kpi-reviews')).toHaveTextContent('2');
    expect(screen.getByTestId('kpi-drafts')).toHaveTextContent('2');

    const recentLink = within(screen.getByTestId('recent-approvals')).getByRole('link', { name: /PRV-2026-0004/i });
    expect(recentLink).toHaveAttribute('href', '/admin/quotes/p1');

    fireEvent.click(screen.getByRole('button', { name: /Anteprima/i }));
    expect(screen.getByTestId('quick-peek-probe')).toHaveTextContent('q-urgent');
  });

  it('shows honest em-dash when median_response_hours or conversion_rate are null', () => {
    load(kpis({ median_response_hours: null, conversion_rate: null, sla_breaches_48h: 0 }));
    render(<KpiDashboard />);
    expect(screen.getByTestId('kpi-response-time')).toHaveTextContent('—');
    expect(screen.getByTestId('kpi-conversion')).toHaveTextContent('—');
    expect(screen.queryByText(/oltre 48h/i)).not.toBeInTheDocument();
  });

  it('handles refresh and error states', () => {
    const refetch = jest.fn();
    load(kpis(), { refetch });
    const { rerender } = render(<KpiDashboard />);
    fireEvent.click(screen.getByRole('button', { name: /Aggiorna/i }));
    expect(refetch).toHaveBeenCalled();

    mockKpis.mockReturnValue({ isPending: false, isError: true } as unknown as ReturnType<typeof useAdminKpis>);
    rerender(<KpiDashboard />);
    expect(screen.getByRole('alert')).toHaveTextContent('Impossibile caricare');
  });
});
