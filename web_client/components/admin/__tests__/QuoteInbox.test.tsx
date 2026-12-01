import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';

import { AdminShellProvider, useAdminShell } from '@/components/admin/AdminShellContext';
import { QuoteInbox } from '../QuoteInbox';
import { useAdminQuotes } from '@/hooks/admin/use-admin';
import type { AdminQuoteListItem } from '@/types/admin-quote';

const replace = jest.fn();
let currentSearch = '';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace }),
  usePathname: () => '/admin/quotes',
  useSearchParams: () => new URLSearchParams(currentSearch),
}));
jest.mock('@/hooks/admin/use-admin');
const mockQuotes = useAdminQuotes as jest.MockedFunction<typeof useAdminQuotes>;

function row(overrides: Partial<AdminQuoteListItem> = {}): AdminQuoteListItem {
  return {
    project_id: 'p1',
    quote_number: 'PRV-2026-0001',
    client_display_name: 'Mario Rossi',
    client_email: 'mario@example.it',
    client_is_guest: false,
    status: 'pending_review',
    delivery_status: 'none',
    grand_total: 816.91,
    item_count: 2,
    channel: 'chat',
    summary: 'Pittura cucina',
    thumbnail_media_id: 'f1',
    locked_by: null,
    created_at: '2026-10-10T14:26:00Z',
    updated_at: '2026-10-10T14:46:00Z',
    ...overrides,
  };
}

function result(items: AdminQuoteListItem[], extra: Record<string, unknown> = {}) {
  mockQuotes.mockReturnValue({
    isPending: false,
    isError: false,
    data: { pages: [{ items, next_cursor: null }], pageParams: [null] },
    hasNextPage: false,
    isFetchingNextPage: false,
    fetchNextPage: jest.fn(),
    ...extra,
  } as unknown as ReturnType<typeof useAdminQuotes>);
}

function QuickPeekProbe() {
  const { quickPeekProjectId } = useAdminShell();
  return <span data-testid="inbox-peek-probe">{quickPeekProjectId ?? 'none'}</span>;
}

describe('QuoteInbox', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    currentSearch = '';
  });

  it('shows who asked, for what, SLA aging badge, Quick-Peek button, and zero transition-all', () => {
    result([row()]);
    render(
      <AdminShellProvider>
        <QuoteInbox />
        <QuickPeekProbe />
      </AdminShellProvider>,
    );
    const item = screen.getByTestId('inbox-row');
    expect(within(item).getByTestId('inbox-number')).toHaveTextContent('PRV-2026-0001');
    expect(within(item).getByTestId('inbox-client')).toHaveTextContent('Mario Rossi');
    expect(item).toHaveTextContent('mario@example.it');
    expect(item).toHaveTextContent('Pittura cucina');
    expect(item).toHaveTextContent('816,91');
    expect(within(item).getByTestId('inbox-status')).toHaveTextContent('Da revisionare');
    expect(within(item).getByTestId('inbox-sla')).toHaveTextContent(/SLA/);
    expect(within(item).getByRole('link')).toHaveAttribute('href', '/admin/quotes/p1');
    expect(item.innerHTML).not.toContain('transition-all');

    fireEvent.click(within(item).getByRole('button', { name: /Anteprima/i }));
    expect(screen.getByTestId('inbox-peek-probe')).toHaveTextContent('p1');
  });

  it('renders Skeleton rows while loading (zero Loader2 spinner)', () => {
    mockQuotes.mockReturnValue({ isPending: true, isError: false } as unknown as ReturnType<typeof useAdminQuotes>);
    render(<QuoteInbox />);
    const loader = screen.getByTestId('inbox-loading');
    expect(loader).toHaveAttribute('role', 'status');
    expect(loader.querySelector('svg')).toBeNull();
  });

  it('labels guests and quotes without data clearly', () => {
    result([row({ client_display_name: null, client_email: null, client_is_guest: true, quote_number: null })]);
    render(<QuoteInbox />);
    expect(screen.getByTestId('inbox-client')).toHaveTextContent('Cliente ospite');
    expect(screen.getByTestId('inbox-number')).toHaveTextContent('Senza numero');
  });

  it('shows delivery problems next to the status', () => {
    result([row({ status: 'sent', delivery_status: 'bounced' })]);
    render(<QuoteInbox />);
    expect(screen.getByTestId('inbox-row')).toHaveTextContent('Email rimbalzata');
  });

  it('initializes from URL ?status=&q= and syncs tab & search changes via router.replace', () => {
    currentSearch = 'status=approved&q=Rossi';
    result([]);
    render(<QuoteInbox />);
    expect(mockQuotes).toHaveBeenLastCalledWith({ status: 'approved', q: 'Rossi' });

    fireEvent.click(screen.getByRole('tab', { name: 'Inviati' }));
    expect(mockQuotes).toHaveBeenLastCalledWith({ status: 'sent', q: 'Rossi' });
    expect(replace).toHaveBeenCalledWith('/admin/quotes?status=sent&q=Rossi', { scroll: false });

    fireEvent.click(screen.getByRole('tab', { name: 'Tutti' }));
    expect(mockQuotes).toHaveBeenLastCalledWith({ status: undefined, q: 'Rossi' });
  });

  it('searches on submit, not on every keystroke', () => {
    result([]);
    render(<QuoteInbox />);
    const input = screen.getByLabelText('Cerca per numero, nome o email');
    fireEvent.change(input, { target: { value: ' PRV-2026-0001 ' } });
    expect(mockQuotes).toHaveBeenLastCalledWith({ status: 'open', q: undefined });
    fireEvent.submit(screen.getByRole('search'));
    expect(mockQuotes).toHaveBeenLastCalledWith({ status: 'open', q: 'PRV-2026-0001' });
    expect(replace).toHaveBeenCalledWith('/admin/quotes?q=PRV-2026-0001', { scroll: false });
    expect(screen.getByTestId('inbox-empty')).toHaveTextContent('PRV-2026-0001');
  });

  it('loads more pages on demand', () => {
    const fetchNextPage = jest.fn();
    result([row()], { hasNextPage: true, fetchNextPage });
    render(<QuoteInbox />);
    fireEvent.click(screen.getByRole('button', { name: 'Carica altri' }));
    expect(fetchNextPage).toHaveBeenCalled();
  });

  it('reports a loading error', () => {
    mockQuotes.mockReturnValue({ isPending: false, isError: true } as unknown as ReturnType<typeof useAdminQuotes>);
    render(<QuoteInbox />);
    expect(screen.getByRole('alert')).toHaveTextContent('Impossibile caricare');
  });
});
