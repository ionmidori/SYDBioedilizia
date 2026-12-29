import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';

import { DossierView } from '../DossierView';
import { confirmLeave } from '@/lib/admin/unsaved-guard';
import * as hooks from '@/hooks/admin/use-admin';
import type { QuoteDossier } from '@/types/admin-quote';
import { quoteRequestSchema, type QuoteRequest } from '@/types/quote';

jest.mock('@/hooks/admin/use-admin');
jest.mock('@/lib/admin/unsaved-guard', () => {
  const actual = jest.requireActual<typeof import('@/lib/admin/unsaved-guard')>('@/lib/admin/unsaved-guard');
  return { ...actual, confirmLeave: jest.fn(actual.confirmLeave) };
});
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const m = hooks as jest.Mocked<typeof hooks>;

function mutation(overrides: Record<string, unknown> = {}) {
  return { mutate: jest.fn(), isPending: false, error: null, reset: jest.fn(), ...overrides };
}

function dossier(overrides: Record<string, unknown> = {}, quote: Record<string, unknown> = {}): QuoteDossier {
  return {
    project_id: 'p1',
    project_name: 'Bagno Trastevere',
    etag: '"v2"',
    client_live: null,
    client_profile_changed: false,
    media: [],
    revisions: [{ version: 2, actor_kind: 'ai', created_at: '2026-10-10T14:26:00Z', change_count: 0 }],
    deliveries: [],
    quote: {
      doc_type: 'quote',
      project_id: 'p1',
      user_id: 'u1',
      quote_number: 'PRV-2026-0001',
      status: 'pending_review',
      delivery_status: 'none',
      version: 2,
      items: [
        { sku: 'PIT-001', description: 'Pittura pareti', unit: 'mq', qty: 10, unit_price: 12.5, total: 125, manual_override: false },
      ],
      financials: { subtotal: 125, vat_rate: 0.22, vat_amount: 27.5, grand_total: 152.5 },
      media: [],
      search_keys: [],
      admin_notes: null,
      request: { summary: 'Ridipingere il bagno di 6 mq', address: 'Via Roma 1, Roma', channel: 'chat' },
      client_snapshot: { uid: 'u1', display_name: 'Mario Rossi', email: 'mario@example.it', is_guest: false },
      review: null,
      created_at: '2026-10-10T14:26:00Z',
      ...quote,
    },
    ...overrides,
  } as QuoteDossier;
}

const mocks = {
  claim: mutation(),
  release: mutation(),
  edit: mutation(),
  approve: mutation(),
  reject: mutation(),
  reopen: mutation(),
  regenerate: mutation(),
  applyProposal: mutation(),
  restoreRevision: mutation(),
};

function setup(data: QuoteDossier, meUid = 'admin-1') {
  m.useAdminDossier.mockReturnValue({ isPending: false, isError: false, data, refetch: jest.fn() } as unknown as ReturnType<
    typeof m.useAdminDossier
  >);
  m.useNow.mockReturnValue(Date.now());
  m.useAdminMe.mockReturnValue({ data: { uid: meUid } } as unknown as ReturnType<typeof m.useAdminMe>);
  m.useClaimQuote.mockReturnValue(mocks.claim as unknown as ReturnType<typeof m.useClaimQuote>);
  m.useReleaseQuote.mockReturnValue(mocks.release as unknown as ReturnType<typeof m.useReleaseQuote>);
  m.useEditQuote.mockReturnValue(mocks.edit as unknown as ReturnType<typeof m.useEditQuote>);
  m.useApproveQuote.mockReturnValue(mocks.approve as unknown as ReturnType<typeof m.useApproveQuote>);
  m.useRejectQuote.mockReturnValue(mocks.reject as unknown as ReturnType<typeof m.useRejectQuote>);
  m.useReopenQuote.mockReturnValue(mocks.reopen as unknown as ReturnType<typeof m.useReopenQuote>);
  m.useRegeneratePdf.mockReturnValue(mocks.regenerate as unknown as ReturnType<typeof m.useRegeneratePdf>);
  m.useApplyProposal.mockReturnValue(mocks.applyProposal as unknown as ReturnType<typeof m.useApplyProposal>);
  m.useRestoreRevision.mockReturnValue(mocks.restoreRevision as unknown as ReturnType<typeof m.useRestoreRevision>);
  m.useAdminRevision.mockReturnValue({ isPending: false, isError: false, data: { diff: [] } } as unknown as ReturnType<
    typeof m.useAdminRevision
  >);
  m.useSendDefaults.mockReturnValue({ isPending: true, isError: false } as unknown as ReturnType<typeof m.useSendDefaults>);
  m.useAdminChat.mockReturnValue({ isPending: true, isError: false } as unknown as ReturnType<typeof m.useAdminChat>);
  return render(<DossierView projectId="p1" />);
}

function expandAll() {
  fireEvent.click(screen.getByTestId('dossier-toggle-all'));
}

describe('DossierView', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    Object.values(mocks).forEach((mock) => Object.assign(mock, mutation()));
  });

  it('opens with who, what and how much — never a raw id', () => {
    setup(dossier());
    expect(screen.getByTestId('dossier-number')).toHaveTextContent('PRV-2026-0001');
    expect(screen.getByTestId('dossier-client')).toHaveTextContent('Mario Rossi');
    expect(screen.getByTestId('dossier-status')).toHaveTextContent('Da revisionare');
    expect(screen.getByTestId('dossier-total')).toHaveTextContent('152,50');
    expandAll();
    expect(screen.getByTestId('request-summary')).toHaveTextContent('Ridipingere il bagno di 6 mq');
    expect(screen.getByTestId('client-card')).toHaveTextContent('mario@example.it');
    expect(screen.getByTestId('gallery-empty')).toBeInTheDocument();
  });

  it('shows the work to quote by hand and the AI warnings, each with its room', () => {
    setup(
      dossier({}, {
        request: {
          summary: 'Rifare il bagno',
          manual_work: [
            { work: 'Rubinetteria (fornitura)', room_id: 'bagno1', room_label: 'Bagno', origin: 'package' },
            { work: 'Vespaio aerato', room_id: 'cantina1', room_label: 'Cantina', origin: 'client_request' },
          ],
          ai_warnings: [
            {
              kind: 'element_kept_but_demolished',
              message: 'Il cliente vuole tenere Sanitari, ma si demoliscono DEM-002',
              room_id: 'bagno1',
              room_label: 'Bagno',
              skus: ['DEM-002'],
            },
            { kind: 'a_kind_added_later', message: 'Controlla le misure', room_id: null, skus: [] },
          ],
        },
      }),
    );
    expandAll();
    // Headings, so a screen-reader user can jump to them.
    expect(screen.getByRole('heading', { name: 'Da quotare a mano' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Da verificare' })).toBeInTheDocument();
    const manual = screen.getByTestId('request-manual-work');
    expect(manual).toHaveTextContent('Da quotare a mano');
    expect(manual).toHaveTextContent('Bagno: Rubinetteria (fornitura)');
    // A room with only manual work has no quote section: the stored label names it, never the raw id.
    expect(manual).toHaveTextContent('Cantina: Vespaio aerato');
    expect(manual).not.toHaveTextContent('cantina1');
    const warnings = screen.getByTestId('request-ai-warnings');
    expect(warnings).toHaveTextContent('Da verificare');
    expect(warnings).toHaveTextContent('Bagno: Il cliente vuole tenere Sanitari');
    expect(within(warnings).getByText('Controlla le misure')).toBeInTheDocument();
  });

  it('shows the price range computed from the sources of the measures, with its precision and policy', () => {
    setup(dossier({}, { estimate: { low: 1100, high: 1400, precision: 90, policy_version: '1.0.0' } }));
    expandAll();
    const range = screen.getByTestId('estimate-range');
    expect(range).toHaveTextContent('Forbice');
    expect(range).toHaveTextContent('1100,00');
    expect(range).toHaveTextContent('1400,00');
    expect(range).toHaveTextContent('precisione 90 %');
    expect(range).toHaveTextContent('policy 1.0.0');
  });

  it.each([
    ['no estimate', {}],
    ['a precision without the range (what the client gets)', { estimate: { precision: 90 } }],
  ])('shows no range with %s', (_label, quote) => {
    setup(dossier({}, quote));
    expandAll();
    expect(screen.queryByTestId('estimate-range')).not.toBeInTheDocument();
  });

  it('shows neither block when the draft has nothing to quote by hand or to check', () => {
    setup(dossier({}, { request: { summary: 'Ridipingere', manual_work: [], ai_warnings: [] } }));
    expandAll();
    expect(screen.queryByTestId('request-manual-work')).not.toBeInTheDocument();
    expect(screen.queryByTestId('request-ai-warnings')).not.toBeInTheDocument();
  });

  it('keeps Approve off while edits are unsaved, then saves only what changed with the ETag', () => {
    setup(dossier());
    expandAll();
    expect(screen.getByTestId('btn-approve')).toBeEnabled();

    fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '20' } });
    // live totals: 20 x 12.50 = 250 + 22% VAT
    expect(screen.getByTestId('totals-grand')).toHaveTextContent('305,00');
    expect(screen.getByTestId('btn-approve')).toBeDisabled();

    fireEvent.click(screen.getByTestId('btn-save'));
    expect(mocks.edit.mutate).toHaveBeenCalledTimes(1);
    const [vars] = mocks.edit.mutate.mock.calls[0];
    expect(vars.etag).toBe('"v2"');
    expect(Object.keys(vars.body)).toEqual(['items']);
    expect(vars.body.items[0]).toMatchObject({ sku: 'PIT-001', qty: 20, total: 250 });
  });

  it('refuses to save invalid lines and says which', () => {
    setup(dossier());
    expandAll();
    fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('btn-save'));
    expect(mocks.edit.mutate).not.toHaveBeenCalled();
    expect(screen.getByText('Quantità non valida')).toBeInTheDocument();
  });

  it('approves the version on screen after confirmation', () => {
    setup(dossier());
    fireEvent.click(screen.getByTestId('btn-approve'));
    const summary = screen.getByTestId('approve-summary');
    expect(within(summary).getByText('PRV-2026-0001')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('approve-confirm'));
    expect(mocks.approve.mutate).toHaveBeenCalledWith('"v2"', expect.any(Object));
  });

  it('does not let a newer version overwrite unsaved work: warns and blocks saving', () => {
    const { rerender } = setup(dossier());
    expandAll();
    fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '20' } });
    // another admin saved meanwhile: the dossier now carries a newer ETag
    m.useAdminDossier.mockReturnValue({
      isPending: false,
      isError: false,
      data: dossier({ etag: '"v3"' }, { version: 3 }),
      refetch: jest.fn(),
    } as unknown as ReturnType<typeof m.useAdminDossier>);
    rerender(<DossierView projectId="p1" />);
    expect(screen.getByTestId('stale-banner')).toBeInTheDocument();
    expect(screen.getByTestId('btn-save')).toBeDisabled();
  });

  it('is read-only while another admin holds the review lock', () => {
    setup(dossier({}, { status: 'in_review', review: { locked_by: 'admin-2', locked_at: new Date().toISOString() } }));
    expandAll();
    expect(screen.getByTestId('locked-banner')).toBeInTheDocument();
    expect(screen.getByTestId('item-qty-0')).toBeDisabled();
    expect(screen.queryByTestId('btn-approve')).not.toBeInTheDocument();
  });

  it('ignores an expired lock', () => {
    const old = new Date(Date.now() - 31 * 60_000).toISOString();
    setup(dossier({}, { status: 'in_review', review: { locked_by: 'admin-2', locked_at: old } }));
    expandAll();
    expect(screen.queryByTestId('locked-banner')).not.toBeInTheDocument();
    expect(screen.getByTestId('item-qty-0')).toBeEnabled();
  });

  it('after approval offers to send, not to edit; sending needs the PDF', () => {
    setup(
      dossier(
        {},
        {
          status: 'approved',
          pdf_blob_path: 'projects/p1/quotes/PRV-2026-0001_r2.pdf',
          pdf_revision: 2,
          review: { approved_revision: 2 },
        },
      ),
    );
    expandAll();
    expect(screen.getByTestId('btn-send')).toBeEnabled();
    expect(screen.getByTestId('btn-reopen')).toBeInTheDocument();
    expect(screen.queryByTestId('btn-approve')).not.toBeInTheDocument();
    expect(screen.getByTestId('item-qty-0')).toBeDisabled();
  });

  it('flags an approved quote whose PDF is missing and disables sending', () => {
    setup(dossier({}, { status: 'approved', review: { approved_revision: 2 } }));
    expect(screen.getByTestId('pdf-missing')).toBeInTheDocument();
    expect(screen.getByTestId('btn-send')).toBeDisabled();
  });

  it('shows the live profile when it differs from the saved snapshot', () => {
    setup(
      dossier({
        client_profile_changed: true,
        client_live: { display_name: 'Mario Bianchi', email: 'nuova@example.it', phone: null },
      }),
    );
    expandAll();
    expect(screen.getByTestId('profile-changed')).toHaveTextContent('nuova@example.it');
  });

  it('adds a line from the price book with the official sku and price, and the draft is then savable', () => {
    setup(dossier());
    m.usePriceBook.mockReturnValue({
      isPending: false,
      isError: false,
      data: {
        items: [{ sku: 'DEM-001', description: 'Demolizione tramezzi', unit: 'mq', unit_price: 25, category: 'Demolizioni', vat_agevolata: false, tags: [] }],
      },
    } as unknown as ReturnType<typeof m.usePriceBook>);
    fireEvent.click(screen.getByTestId('add-from-price-book'));
    fireEvent.click(screen.getByRole('button', { name: 'Aggiungi DEM-001' }));

    // Section 4 and the newly added item auto-expand
    expect(screen.getAllByTestId('items-row')).toHaveLength(2);
    expect(screen.getByTestId('item-price-1')).toHaveValue(25);
    expect(screen.getByTestId('btn-save')).toBeEnabled();
    expect(screen.getByTestId('btn-approve')).toBeDisabled(); // unsaved: save first
    // 10 x 12.50 + 1 x 25 = 150 + 22% VAT
    fireEvent.click(within(screen.getByTestId('dossier-section-totals')).getByRole('button'));
    expect(screen.getByTestId('totals-grand')).toHaveTextContent('183,00');
  });

  it('offers no price book search once the quote is no longer editable', () => {
    setup(dossier({}, { status: 'approved' }));
    expect(screen.queryByTestId('add-from-price-book')).not.toBeInTheDocument();
  });

  describe('a change the client asked in the chat while the team has the quote', () => {
    const followup = { requested_at: '2026-10-12T08:30:00Z', count: 2, version: 2 };

    it('tells the admin, with when and how many times', () => {
      setup(dossier({}, { status: 'in_review', client_followup: followup }));
      const banner = screen.getByTestId('client-followup-banner');
      expect(banner).toHaveTextContent('Il cliente ha chiesto modifiche in chat');
      expect(banner).toHaveTextContent('2 richieste');
      expect(within(banner).getByRole('link', { name: 'leggi la chat' })).toHaveAttribute('href', '#chat-cliente');
    });

    it('shows the client chat in the dossier', () => {
      setup(dossier({}, { status: 'in_review', client_followup: followup }));
      fireEvent.click(within(screen.getByTestId('dossier-section-chat')).getByRole('button'));
      expect(screen.getByTestId('dossier-chat')).toBeInTheDocument();
      expect(m.useAdminChat).toHaveBeenCalledWith('p1');
    });

    it('is no longer shown once the quote moved to a newer version', () => {
      setup(dossier({}, { status: 'in_review', version: 3, client_followup: followup }));
      expect(screen.queryByTestId('client-followup-banner')).not.toBeInTheDocument();
    });

    it('is no longer shown once the quote was sent', () => {
      setup(dossier({}, { status: 'sent', sent_at: '2026-10-13T08:00:00Z', client_followup: followup }));
      expect(screen.queryByTestId('client-followup-banner')).not.toBeInTheDocument();
    });

    it('is not shown without a request', () => {
      setup(dossier({}, { status: 'in_review' }));
      expect(screen.queryByTestId('client-followup-banner')).not.toBeInTheDocument();
    });
  });

  describe('revising a quote that was already sent', () => {
    const sent = (overrides: Record<string, unknown> = {}) =>
      dossier(
        {
          deliveries: [
            { delivery_id: 'd1', to: 'mario@example.it', cc: [], revision: 2, status: 'sent', provider: 'smtp', attempts: 1, created_by: 'a', created_at: '2026-10-11T10:25:00Z', sent_at: '2026-10-11T10:25:35Z' },
          ],
        },
        {
          status: 'sent',
          sent_at: '2026-10-11T10:25:35Z',
          pdf_blob_path: 'projects/p1/quotes/PRV-2026-0001_r2.pdf',
          pdf_revision: 2,
          review: { approved_revision: 2 },
          ...overrides,
        },
      );

    it('offers to revise a sent quote, and nothing else that would change it', () => {
      setup(sent());
      expandAll();
      expect(screen.getByTestId('btn-revise')).toBeEnabled();
      expect(screen.queryByTestId('btn-approve')).not.toBeInTheDocument();
      expect(screen.queryByTestId('btn-reopen')).not.toBeInTheDocument();
      expect(screen.getByTestId('item-qty-0')).toBeDisabled();
    });

    it('does not offer it before the quote has gone out', () => {
      setup(dossier());
      expect(screen.queryByTestId('btn-revise')).not.toBeInTheDocument();
    });

    it('warns that the client already has it and that a new revision will be created', () => {
      setup(sent());
      fireEvent.click(screen.getByTestId('btn-revise'));
      const warning = screen.getByTestId('revise-warning');
      expect(warning).toHaveTextContent('già stato inviato al cliente');
      expect(warning).toHaveTextContent('mario@example.it');
      expect(warning).toHaveTextContent('nuova revisione');
      expect(warning).toHaveTextContent('rev. 3'); // the sent one is version 2
      expect(warning).toHaveTextContent('PRV-2026-0001');
      expect(warning).toHaveTextContent('conserva la versione');
    });

    it('does not claim a date when the send was never confirmed', () => {
      setup(
        dossier(
          { deliveries: [] },
          { status: 'sent', sent_at: null, delivery_status: 'failed', pdf_blob_path: 'x.pdf', pdf_revision: 2, review: { approved_revision: 2 } },
        ),
      );
      fireEvent.click(screen.getByTestId('btn-revise'));
      const warning = screen.getByTestId('revise-warning');
      expect(warning).toHaveTextContent('non confermato');
    });

    it('needs a written reason, then reopens the quote', () => {
      setup(sent());
      fireEvent.click(screen.getByTestId('btn-revise'));
      expect(screen.getByTestId('reason-confirm')).toBeDisabled();
      fireEvent.change(screen.getByTestId('reason-input'), { target: { value: 'Prezzo del materiale cambiato' } });
      fireEvent.click(screen.getByTestId('reason-confirm'));
      expect(mocks.reopen.mutate).toHaveBeenCalledWith('Prezzo del materiale cambiato', expect.any(Object));
    });

    it('keeps reminding that the client has the earlier version while it is revised or re-approved', () => {
      setup(sent({ status: 'in_review' }));
      const banner = screen.getByTestId('sent-before-banner');
      expect(banner).toHaveTextContent('già stato inviato a mario@example.it');
      expect(banner).toHaveTextContent('nuova revisione');
    });

    it.each(['draft', 'pending_review'])('reminds it too for a %s revision the client opened in the chat', (status) => {
      setup(sent({ status, version: 3 }));
      expect(screen.getByTestId('sent-before-banner')).toHaveTextContent('già stato inviato a mario@example.it');
    });

    it('shows no such reminder on a quote that was never sent', () => {
      setup(dossier({}, { status: 'in_review' }));
      expect(screen.queryByTestId('sent-before-banner')).not.toBeInTheDocument();
    });

    it('the plain reopen of an approved quote has no warning (nothing reached the client)', () => {
      setup(dossier({}, { status: 'approved', pdf_blob_path: 'x.pdf', pdf_revision: 2, review: { approved_revision: 2 } }));
      fireEvent.click(screen.getByTestId('btn-reopen'));
      expect(screen.queryByTestId('revise-warning')).not.toBeInTheDocument();
    });
  });

  describe('edits around a save', () => {
    function withDossier(data: QuoteDossier, isFetching: boolean) {
      m.useAdminDossier.mockReturnValue({ isPending: false, isError: false, isFetching, data, refetch: jest.fn() } as unknown as ReturnType<
        typeof m.useAdminDossier
      >);
    }

    it('an edit typed right after a save builds on the saved version: no false conflict when the refetch lands', () => {
      const { rerender } = setup(dossier());
      expandAll();
      mocks.edit.mutate.mockImplementation((_vars, options) => options.onSuccess({ version: 3, etag: '"v3"' }));
      fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '20' } });
      fireEvent.click(screen.getByTestId('btn-save'));

      fireEvent.change(screen.getByTestId('admin-notes'), { target: { value: 'Nota per il cliente' } });
      const saved = dossier({ etag: '"v3"' }, { version: 3 });
      saved.quote.items = [{ ...saved.quote.items[0], qty: 20, total: 250 }];
      withDossier(saved, false);
      rerender(<DossierView projectId="p1" />);

      expect(screen.queryByTestId('stale-banner')).not.toBeInTheDocument();
      expect(screen.getByTestId('admin-notes')).toHaveValue('Nota per il cliente');
      expect(screen.getByTestId('item-qty-0')).toHaveValue(20);
      expect(screen.getByTestId('btn-save')).toBeEnabled();
    });

    it('nothing can be edited while the refetch after a save is on its way', () => {
      const { rerender } = setup(dossier());
      expandAll();
      mocks.edit.mutate.mockImplementation((_vars, options) => options.onSuccess({ version: 3, etag: '"v3"' }));
      fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '20' } });
      fireEvent.click(screen.getByTestId('btn-save'));
      withDossier(dossier(), true);
      rerender(<DossierView projectId="p1" />);
      expect(screen.getByTestId('item-qty-0')).toBeDisabled();
      expect(screen.getByTestId('admin-notes')).toBeDisabled();
      expect(screen.getByTestId('vat-percent')).toBeDisabled();
      expect(screen.queryByTestId('add-from-price-book')).not.toBeInTheDocument();
    });

    it('the price book search closes when editing stops and does not pop back open when it resumes', () => {
      const { rerender } = setup(dossier());
      m.usePriceBook.mockReturnValue({ isPending: false, isError: false, data: { items: [] } } as unknown as ReturnType<typeof m.usePriceBook>);
      fireEvent.click(screen.getByTestId('add-from-price-book'));
      expect(screen.getByTestId('picker-search')).toBeInTheDocument();

      // another admin takes the review lock: read-only
      withDossier(dossier({}, { status: 'in_review', review: { locked_by: 'admin-2', locked_at: new Date().toISOString() } }), false);
      rerender(<DossierView projectId="p1" />);
      expect(screen.queryByTestId('picker-search')).not.toBeInTheDocument();

      // the lock expires / is released: editing resumes, the dialog stays closed
      withDossier(dossier({}, { status: 'in_review', review: null }), false);
      rerender(<DossierView projectId="p1" />);
      expect(screen.getByTestId('add-from-price-book')).toBeInTheDocument();
      expect(screen.queryByTestId('picker-search')).not.toBeInTheDocument();
    });
  });

  it('asks before leaving through the back link while edits are unsaved', () => {
    setup(dossier());
    expandAll();
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(false);
    const back = screen.getByRole('link', { name: /Preventivi/ });
    expect(fireEvent.click(back)).toBe(true); // nothing unsaved: free to go
    fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '20' } });
    expect(fireEvent.click(back)).toBe(false); // prevented
    expect(confirm).toHaveBeenCalledTimes(1);
    confirm.mockRestore();
  });

  describe('right after a save', () => {
    function withDossier(data: QuoteDossier, isFetching: boolean) {
      m.useAdminDossier.mockReturnValue({
        isPending: false,
        isError: false,
        isFetching,
        data,
        refetch: jest.fn(),
      } as unknown as ReturnType<typeof m.useAdminDossier>);
    }

    it('keeps the saved edits on screen, with no false conflict, until the refetched dossier arrives', () => {
      const { rerender } = setup(dossier());
      expandAll();
      mocks.edit.mutate.mockImplementation((_vars, options) => options.onSuccess({ version: 3, etag: '"v3"' }));

      fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '20' } });
      fireEvent.click(screen.getByTestId('btn-save'));

      // the server accepted the edit, the old dossier ("v2") is still in the cache while it refetches
      withDossier(dossier(), true);
      rerender(<DossierView projectId="p1" />);
      expect(screen.getByTestId('item-qty-0')).toHaveValue(20);
      expect(screen.queryByTestId('stale-banner')).not.toBeInTheDocument();
      expect(screen.getByTestId('btn-approve')).toBeDisabled();

      // the refetch lands with the new ETag and the saved values
      const saved = dossier({ etag: '"v3"' }, { version: 3 });
      saved.quote.items = [{ ...saved.quote.items[0], qty: 20, total: 250 }];
      withDossier(saved, false);
      rerender(<DossierView projectId="p1" />);
      expect(screen.getByTestId('item-qty-0')).toHaveValue(20);
      expect(screen.queryByTestId('stale-banner')).not.toBeInTheDocument();
      expect(screen.queryByTestId('btn-save')).not.toBeInTheDocument();
      expect(screen.getByTestId('btn-approve')).toBeEnabled();

      // typing again starts from the NEW version, not the one before the save
      fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '25' } });
      fireEvent.click(screen.getByTestId('btn-save'));
      expect(mocks.edit.mutate.mock.calls[1][0].etag).toBe('"v3"');
    });

    it('does not show unsaved edits once the quote is no longer editable', () => {
      const { rerender } = setup(dossier());
      expandAll();
      fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '99' } });

      // rejected meanwhile (same ETag): the read-only view shows the saved version
      withDossier(dossier({}, { status: 'rejected' }), false);
      rerender(<DossierView projectId="p1" />);
      expect(screen.getByTestId('item-qty-0')).toHaveValue(10);
      expect(screen.getByTestId('dossier-total')).toHaveTextContent('152,50');
      expect(screen.queryByTestId('btn-discard')).not.toBeInTheDocument();

      // unsaved guard must also clear when the quote is no longer editable
      const confirm = jest.spyOn(window, 'confirm').mockReturnValue(false);
      const back = screen.getByRole('link', { name: /Preventivi/ });
      expect(back.className).toContain('hidden');
      expect(back.className).toContain('md:inline-flex');
      expect(fireEvent.click(back)).toBe(true);
      expect(confirm).not.toHaveBeenCalled();
      confirm.mockRestore();
    });
  });
});

describe('quoteRequestSchema', () => {
  it('reads a draft whose works or warnings come from a newer backend', () => {
    // An unknown origin or kind must not make the whole quote unreadable.
    const parsed = quoteRequestSchema.parse({
      manual_work: [{ work: 'Lavoro', origin: 'an_origin_added_later' }],
      ai_warnings: [{ kind: 'a_kind_added_later', message: 'Controlla' }],
    });
    expect(parsed.manual_work[0].origin).toBe('an_origin_added_later');
    expect(parsed.ai_warnings[0].skus).toEqual([]);
  });
});

describe('DossierView — AI revision proposal', () => {
  const PROPOSAL = {
    based_on_version: 2,
    created_at: '2026-11-19T10:00:00Z',
    summary: 'Aggiunto il salone',
    items: [{ sku: 'PIT-001', description: 'Pittura', unit: 'mq', qty: 30, unit_price: 12, total: 360, manual_override: false }],
    rooms: [],
    financials: { subtotal: 360, vat_rate: 0.22, vat_amount: 79.2, grand_total: 439.2 },
    estimate: null,
    manual_work: [],
    ai_warnings: [],
    applied_at: null,
  };

  beforeEach(() => {
    jest.clearAllMocks();
    Object.values(mocks).forEach((mock) => Object.assign(mock, mutation()));
  });

  it('applies the proposal with the dossier ETag after the confirmation', () => {
    setup(dossier({ proposal: PROPOSAL }, { rooms: [] }));
    expandAll();
    const panel = screen.getByTestId('dossier-proposal');
    fireEvent.click(within(panel).getByRole('button', { name: 'Applica alla bozza' }));
    fireEvent.click(within(panel).getByRole('button', { name: 'Conferma' }));
    expect(mocks.applyProposal.mutate).toHaveBeenCalledWith(
      { etag: '"v2"', proposalCreatedAt: '2026-11-19T10:00:00Z' },
      expect.any(Object),
    );
  });

  it('cannot apply while another admin holds the quote', () => {
    setup(
      dossier({ proposal: PROPOSAL }, { rooms: [], status: 'in_review', review: { locked_by: 'admin-2', locked_at: new Date().toISOString() } }),
    );
    expandAll();
    expect(within(screen.getByTestId('dossier-proposal')).getByRole('button', { name: 'Applica alla bozza' })).toBeDisabled();
  });

  it('shows no panel without a proposal', () => {
    setup(dossier());
    expect(screen.queryByTestId('dossier-section-proposal')).not.toBeInTheDocument();
    expect(screen.queryByTestId('dossier-proposal')).not.toBeInTheDocument();
  });
});

describe('DossierView — rooms the client cleared (D8)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    Object.values(mocks).forEach((mock) => Object.assign(mock, mutation()));
  });

  it('names each room the client cleared from the chat, with the date', () => {
    setup(dossier({ archived_rooms: [{ room_id: 'bagno1', label: 'Bagno', cleared_at: '2026-11-20T10:00:00Z' }] }));
    expandAll();
    const panel = screen.getByRole('region', { name: 'Stanze archiviate dal cliente' });
    expect(within(panel).getByText('Bagno')).toBeInTheDocument();
    expect(within(panel).getByText(/20\/11\/2026|20 nov/i)).toBeInTheDocument();
    expect(panel).toHaveTextContent(/fuori dalla scheda del cliente/i);
  });

  it('shows nothing when no room was cleared', () => {
    setup(dossier());
    expandAll();
    expect(screen.queryByRole('region', { name: 'Stanze archiviate dal cliente' })).not.toBeInTheDocument();
  });
});


describe('DossierView — restore a revision', () => {
  const REVISIONS = [
    { version: 1, actor_kind: 'ai', created_at: '2026-11-27T10:00:00Z', change_count: 12 },
    { version: 2, actor_kind: 'ai', created_at: '2026-11-29T19:15:00Z', change_count: 16 },
  ];

  beforeEach(() => {
    jest.clearAllMocks();
    Object.values(mocks).forEach((mock) => Object.assign(mock, mutation()));
  });

  it('restoring a revision shows the success notice', () => {
    mocks.restoreRevision.mutate.mockImplementation(
      (_vars: unknown, options: { onSuccess: (r: { version: number }) => void }) => options.onSuccess({ version: 3 }),
    );
    setup(dossier({ revisions: REVISIONS }));
    expandAll();
    const timeline = screen.getByTestId('revision-timeline');
    fireEvent.click(within(timeline).getByRole('button', { name: /Rev\. 1/ }));
    fireEvent.click(within(timeline).getByRole('button', { name: 'Ripristina questa revisione' }));
    fireEvent.click(within(timeline).getByRole('button', { name: 'Conferma' }));

    expect(mocks.restoreRevision.mutate).toHaveBeenCalledWith({ etag: '"v2"', version: 1 }, expect.any(Object));
    expect(screen.getByText('Revisione 1 ripristinata: nuova revisione 3.')).toBeInTheDocument();
  });

  it('cannot restore while another admin holds the quote', () => {
    setup(
      dossier({ revisions: REVISIONS }, { status: 'in_review', review: { locked_by: 'admin-2', locked_at: new Date().toISOString() } }),
    );
    expandAll();
    const timeline = screen.getByTestId('revision-timeline');
    fireEvent.click(within(timeline).getByRole('button', { name: /Rev\. 1/ }));
    expect(within(timeline).getByRole('button', { name: 'Ripristina questa revisione' })).toBeDisabled();
  });
});

describe('DossierView — collapsible numbered outline', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    Object.values(mocks).forEach((mock) => Object.assign(mock, mutation()));
  });

  it('starts with all sections collapsed, showing sequential numbers and compact summaries while hiding inner details', () => {
    setup(dossier());

    expect(screen.getByTestId('dossier-section-request')).toHaveTextContent('1');
    expect(screen.getByTestId('dossier-section-request')).toHaveTextContent('Cosa chiede il cliente');
    expect(screen.getByTestId('dossier-section-media')).toHaveTextContent('2');
    expect(screen.getByTestId('dossier-section-chat')).toHaveTextContent('3');
    expect(screen.getByTestId('dossier-section-items')).toHaveTextContent('4');
    expect(screen.getByTestId('dossier-section-totals')).toHaveTextContent('5');
    expect(screen.getByTestId('dossier-section-client')).toHaveTextContent('6');
    expect(screen.getByTestId('dossier-section-revisions')).toHaveTextContent('7');
    expect(screen.getByTestId('dossier-section-deliveries')).toHaveTextContent('8');

    // Inner details are hidden while collapsed
    expect(screen.queryByTestId('request-summary')).not.toBeInTheDocument();
    expect(screen.queryByTestId('gallery-empty')).not.toBeInTheDocument();
    expect(screen.queryByTestId('dossier-chat')).not.toBeInTheDocument();
    expect(screen.queryByTestId('item-qty-0')).not.toBeInTheDocument();
    expect(screen.queryByTestId('admin-notes')).not.toBeInTheDocument();
    expect(screen.queryByTestId('client-name')).not.toBeInTheDocument();
    expect(screen.queryByTestId('revision-timeline')).not.toBeInTheDocument();
    expect(screen.queryByTestId('delivery-log')).not.toBeInTheDocument();
  });

  it('toggles every section, room, and item with Espandi tutto / Comprimi tutto', () => {
    setup(
      dossier(
        {},
        {
          rooms: [
            { room_id: 'bagno1', room_label: 'Bagno', room_type: 'bagno', room_subtotal: 125 },
            { room_id: 'cucina1', room_label: 'Cucina', room_type: 'cucina', room_subtotal: 0 },
          ],
          items: [
            { sku: 'BAG-001', description: 'Rimozione sanitari', unit: 'pz', qty: 2, unit_price: 62.5, total: 125, manual_override: false, room_id: 'bagno1' },
          ],
        },
      ),
    );

    const toggle = screen.getByTestId('dossier-toggle-all');
    expect(toggle).toHaveTextContent('Espandi tutto');
    fireEvent.click(toggle);

    expect(toggle).toHaveTextContent('Comprimi tutto');
    expect(screen.getByTestId('request-summary')).toBeInTheDocument();
    expect(screen.getByTestId('item-qty-0')).toBeInTheDocument();
    expect(screen.getByTestId('admin-notes')).toBeInTheDocument();
    expect(screen.getByTestId('client-name')).toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveTextContent('Espandi tutto');
    expect(screen.queryByTestId('item-qty-0')).not.toBeInTheDocument();
    expect(screen.queryByTestId('request-summary')).not.toBeInTheDocument();
  });

  it('clicking "leggi la chat" in the follow-up banner auto-expands section 3 Chat del cliente', () => {
    setup(
      dossier(
        {},
        {
          status: 'in_review',
          client_followup: { requested_at: '2026-10-12T08:30:00Z', count: 1, version: 2 },
        },
      ),
    );

    expect(screen.queryByTestId('dossier-chat')).not.toBeInTheDocument();
    expect(screen.getByTestId('dossier-section-chat')).toHaveAttribute('id', 'chat-cliente');

    const banner = screen.getByTestId('client-followup-banner');
    fireEvent.click(within(banner).getByRole('link', { name: 'leggi la chat' }));
    expect(screen.getByTestId('dossier-chat')).toBeInTheDocument();
  });

  it('auto-expands section 4, room, and offending item when saving with a hidden invalid item', () => {
    setup(
      dossier(
        {},
        {
          rooms: [{ room_id: 'bagno1', room_label: 'Bagno', room_type: 'bagno', room_subtotal: 125 }],
          items: [
            { sku: 'BAG-001', description: 'Rimozione sanitari', unit: 'pz', qty: 2, unit_price: 62.5, total: 125, manual_override: false, room_id: 'bagno1' },
          ],
        },
      ),
    );

    // Open -> invalidate -> collapse all -> click Save
    expandAll();
    fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('dossier-toggle-all'));
    expect(screen.queryByTestId('item-qty-0')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('btn-save'));
    expect(mocks.edit.mutate).not.toHaveBeenCalled();
    expect(screen.getByTestId('item-qty-0')).toBeInTheDocument();
    expect(screen.getByText('Quantità non valida')).toBeInTheDocument();

    // Typing a valid quantity must NOT collapse the item or drop focus mid-typing
    fireEvent.change(screen.getByTestId('item-qty-0'), { target: { value: '5' } });
    expect(screen.getByTestId('item-qty-0')).toBeInTheDocument();
    expect(screen.getByTestId('item-qty-0')).toHaveValue(5);
  });

  it('auto-expands Note e totali when saving with an invalid VAT while collapsed and keeps it open while typing a valid VAT', () => {
    setup(dossier());

    expandAll();
    fireEvent.change(screen.getByTestId('vat-percent'), { target: { value: '99' } });
    fireEvent.click(screen.getByTestId('dossier-toggle-all'));
    expect(screen.queryByTestId('vat-percent')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('btn-save'));
    expect(mocks.edit.mutate).not.toHaveBeenCalled();
    expect(screen.getByTestId('vat-percent')).toBeInTheDocument();
    expect(screen.getByText(/L'IVA deve essere tra 0 e 50%/)).toBeInTheDocument();

    // Typing a valid VAT must keep Note e totali expanded
    fireEvent.change(screen.getByTestId('vat-percent'), { target: { value: '22' } });
    expect(screen.getByTestId('vat-percent')).toBeInTheDocument();
    expect(screen.getByTestId('vat-percent')).toHaveValue(22);
  });

  it('picking an item from Dal listino on a multi-room quote auto-expands section 4, Generale room, and the new item', () => {
    setup(
      dossier(
        {},
        {
          rooms: [{ room_id: 'bagno1', room_label: 'Bagno', room_type: 'bagno', room_subtotal: 125 }],
          items: [
            { sku: 'BAG-001', description: 'Rimozione sanitari', unit: 'pz', qty: 2, unit_price: 62.5, total: 125, manual_override: false, room_id: 'bagno1' },
          ],
        },
      ),
    );
    m.usePriceBook.mockReturnValue({
      isPending: false,
      isError: false,
      data: {
        items: [{ sku: 'DEM-001', description: 'Demolizione tramezzi', unit: 'mq', unit_price: 25, category: 'Demolizioni', vat_agevolata: false, tags: [] }],
      },
    } as unknown as ReturnType<typeof m.usePriceBook>);

    fireEvent.click(screen.getByTestId('add-from-price-book'));
    fireEvent.click(screen.getByRole('button', { name: 'Aggiungi DEM-001' }));

    expect(screen.getByTestId('item-price-1')).toBeInTheDocument();
    expect(screen.getByTestId('item-price-1')).toHaveValue(25);
  });
});

describe('DossierView — enterprise shell & skeleton polish', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    Object.values(mocks).forEach((mock) => Object.assign(mock, mutation()));
  });

  it('renders a structural DossierSkeleton while pending (zero Loader2 spinner)', () => {
    m.useAdminDossier.mockReturnValue({ isPending: true, isError: false } as unknown as ReturnType<
      typeof m.useAdminDossier
    >);
    m.useAdminMe.mockReturnValue({ data: { uid: 'admin-1', email: 'a@syd.it', role: 'admin', mfa: false } } as ReturnType<
      typeof m.useAdminMe
    >);
    render(<DossierView projectId="p1" />);
    const skel = screen.getByTestId('dossier-skeleton');
    expect(skel).toHaveAttribute('role', 'status');
    expect(skel.querySelector('svg')).toBeNull();
  });

  it('renders a desktop-sticky action bar (not overlapping mobile header) with min-h-11 buttons', () => {
    setup(dossier());
    const toolbar = screen.getByRole('toolbar', { name: 'Azioni sul preventivo' });
    expect(toolbar.className).toContain('md:sticky');
    expect(toolbar.className.split(/\s+/)).not.toContain('sticky');
    const approveBtn = screen.getByTestId('btn-approve');
    expect(approveBtn.className).toContain('min-h-11');
    expect(approveBtn.className).toContain('touch-manipulation');
  });

  it('says the client moved to another chat, links their other quotes and locks nothing', () => {
    const { unmount } = setup(dossier());
    expect(screen.queryByTestId('client-other-quotes')).not.toBeInTheDocument();
    const enabled = screen.getAllByRole('button').filter((button) => !button.hasAttribute('disabled')).length;
    unmount();

    setup(dossier({
      chat_frozen: true,
      other_quotes: [{ project_id: 'p2', quote_number: 'PRV-2026-0009', status: 'sent', updated_at: '2026-12-01T10:00:00Z' }],
    }));

    expect(screen.getByTestId('client-other-quotes')).toHaveTextContent("Il cliente ha aperto un'altra chat.");
    expect(screen.getByRole('link', { name: 'PRV-2026-0009' })).toHaveAttribute('href', '/admin/quotes/p2');
    expect(screen.getAllByRole('button').filter((button) => !button.hasAttribute('disabled'))).toHaveLength(enabled);

    // The edits not saved yet live in this page: the link asks first, like the other ways out.
    jest.mocked(confirmLeave).mockReturnValueOnce(false);
    expect(fireEvent.click(screen.getByRole('link', { name: 'PRV-2026-0009' }))).toBe(false);
  });
});

describe('DossierView — floor and lift of the building', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    Object.values(mocks).forEach((mock) => Object.assign(mock, mutation()));
  });

  function showRequest(building: Partial<QuoteRequest>) {
    setup(dossier({}, { request: { summary: 'Rifare il bagno', ...building } }));
    expandAll();
  }

  it.each<[string, Partial<QuoteRequest>, string]>([
    ['an upper floor', { floor_number: 4 }, '4° piano'],
    ['the ground floor', { floor_number: 0 }, 'piano terra'],
    ['below the ground', { floor_number: -1 }, 'piano -1'],
    ['a home on two floors', { floor_number: 4, second_floor: 5 }, '4° piano e 5° piano (su due piani)'],
    ['no floor', { floor_number: null }, 'non indicato'],
  ])('writes the floor of %s', (_case, building, text) => {
    showRequest(building);
    expect(screen.getByTestId('request-floor').textContent).toBe(`Piano:${text}`);
  });

  it.each<[string, Partial<QuoteRequest>, string]>([
    ['there', { has_elevator: true }, 'sì'],
    ['not there', { has_elevator: false }, 'no'],
    ['unknown', { has_elevator: null }, 'non indicato'],
  ])('says the lift is %s', (_case, building, text) => {
    showRequest(building);
    // Exact text: as a substring, 'no' would also match 'non indicato'.
    expect(screen.getByTestId('request-elevator').textContent).toBe(`Ascensore:${text}`);
  });

  it('says both are not given on a quote saved without them', () => {
    showRequest({});
    expect(screen.getByTestId('request-floor')).toHaveTextContent('Piano:non indicato');
    expect(screen.getByTestId('request-elevator')).toHaveTextContent('Ascensore:non indicato');
  });
});
