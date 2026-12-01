import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';

import { AdminShellProvider, useAdminShell } from '../AdminShellContext';
import { QuoteQuickPeekDrawer } from '../QuoteQuickPeekDrawer';
import { useAdminDossier, useClaimQuote } from '@/hooks/admin/use-admin';
import type { QuoteDossier } from '@/types/admin-quote';

jest.mock('@/hooks/admin/use-admin');
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const mockDossier = useAdminDossier as jest.MockedFunction<typeof useAdminDossier>;
const mockClaim = useClaimQuote as jest.MockedFunction<typeof useClaimQuote>;

const SAMPLE_DOSSIER: QuoteDossier = {
  project_id: 'proj-1',
  etag: '"v2"',
  quote: {
    version: 2,
    quote_number: 'PRV-2026-0042',
    status: 'pending_review',
    delivery_status: 'none',
    channel: 'chat',
    created_at: '2026-11-27T08:00:00Z',
    updated_at: '2026-11-28T08:00:00Z',
    submitted_at: '2026-11-27T08:00:00Z',
    client_snapshot: {
      display_name: 'Elena Conti',
      email: 'elena@example.it',
      phone: '+39 333 1234567',
    },
    financials: {
      subtotal: 10000,
      vat_rate: 0.22,
      vat_amount: 2200,
      grand_total: 12200,
    },
    items: [
      { id: 'i1', sku: 'DEM-001', description: 'Demolizione', unit: 'mq', qty: 10, unit_price: 50, total: 500, manual_override: false },
      { id: 'i2', sku: 'PAV-001', description: 'Posa gres', unit: 'mq', qty: 20, unit_price: 90, total: 1800, manual_override: false },
    ],
    sections: [],
    rooms: [{ room_id: 'r1', room_label: 'Bagno principale', room_type: 'bagno', room_subtotal: 12200 }],
    review: {},
  } as unknown as QuoteDossier['quote'],
  media: [
    { media_id: 'm1', kind: 'input_photo', label: 'Parete doccia', url: null },
    { media_id: 'm2', kind: 'render', label: 'Render finale', url: null },
  ],
  revisions: [],
  deliveries: [],
  archived_rooms: [],
  client_profile_changed: false,
  proposal: null,
};

function Trigger({ projectId }: { projectId: string }) {
  const { openQuickPeek } = useAdminShell();
  return (
    <button type="button" onClick={() => openQuickPeek(projectId)}>
      Apri anteprima
    </button>
  );
}

describe('QuoteQuickPeekDrawer', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: jest.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        addListener: jest.fn(),
        removeListener: jest.fn(),
        dispatchEvent: jest.fn(),
      })),
    });
    mockDossier.mockReturnValue({
      isPending: false,
      isError: false,
      data: SAMPLE_DOSSIER,
    } as unknown as ReturnType<typeof useAdminDossier>);
    mockClaim.mockReturnValue({
      mutate: jest.fn(),
      isPending: false,
      isError: false,
    } as unknown as ReturnType<typeof useClaimQuote>);
  });

  it('does not fetch dossier while closed', () => {
    render(
      <AdminShellProvider>
        <QuoteQuickPeekDrawer />
      </AdminShellProvider>,
    );
    expect(mockDossier).not.toHaveBeenCalled();
  });

  it('renders quote summary, media count, claim button, and full dossier link when opened', () => {
    const claimMutate = jest.fn();
    mockClaim.mockReturnValue({
      mutate: claimMutate,
      isPending: false,
      isError: false,
    } as unknown as ReturnType<typeof useClaimQuote>);

    render(
      <AdminShellProvider>
        <Trigger projectId="proj-1" />
        <QuoteQuickPeekDrawer />
      </AdminShellProvider>,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Apri anteprima' }));
    expect(mockDossier).toHaveBeenCalledWith('proj-1', true);
    expect(screen.getByText('PRV-2026-0042')).toBeInTheDocument();
    expect(screen.getByText('Elena Conti')).toBeInTheDocument();
    expect(screen.getByText(/Bagno principale/)).toBeInTheDocument();
    expect(screen.getByText(/12\.200/)).toBeInTheDocument();
    expect(screen.getByText('Parete doccia')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Prendi in carico/i }));
    expect(claimMutate).toHaveBeenCalled();

    const fullLink = screen.getByRole('link', { name: /Apri Dossier completo/i });
    expect(fullLink).toHaveAttribute('href', '/admin/quotes/proj-1');
  });

  it('uses submitted_at for SLA aging and renders a modal dialog with backdrop scrim', () => {
    const sixHoursAgo = new Date(Date.now() - 6 * 3_600_000).toISOString();
    const tenDaysAgo = new Date(Date.now() - 10 * 24 * 3_600_000).toISOString();
    mockDossier.mockReturnValue({
      isPending: false,
      isError: false,
      data: {
        ...SAMPLE_DOSSIER,
        quote: {
          ...SAMPLE_DOSSIER.quote,
          created_at: tenDaysAgo,
          submitted_at: sixHoursAgo,
        },
      },
    } as unknown as ReturnType<typeof useAdminDossier>);

    render(
      <AdminShellProvider>
        <Trigger projectId="proj-1" />
        <QuoteQuickPeekDrawer />
      </AdminShellProvider>,
    );

    const trigger = screen.getByRole('button', { name: 'Apri anteprima' });
    trigger.focus();
    fireEvent.click(trigger);

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByTestId('quick-peek-overlay')).toBeInTheDocument();
    expect(screen.getByText('6h')).toBeInTheDocument();
    expect(screen.queryByText(/SLA/)).not.toBeInTheDocument();
  });
});
