import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';

import { AdminCommandPalette } from '../AdminCommandPalette';
import { AdminShellProvider } from '../AdminShellContext';
import { adminApi } from '@/lib/admin/admin-api';
import { setUnsaved } from '@/lib/admin/unsaved-guard';

const push = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ push }) }));
jest.mock('@/lib/admin/admin-api', () => ({
  ...jest.requireActual('@/lib/admin/admin-api'),
  adminApi: {
    listQuotes: jest.fn(),
  },
}));

function renderPalette() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidateSpy = jest.spyOn(client, 'invalidateQueries');
  const utils = render(
    <QueryClientProvider client={client}>
      <AdminShellProvider>
        <AdminCommandPalette />
      </AdminShellProvider>
    </QueryClientProvider>,
  );
  return { ...utils, invalidateSpy };
}

describe('AdminCommandPalette', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    setUnsaved('palette-test', false);
    (adminApi.listQuotes as jest.Mock).mockResolvedValue({ items: [], next_cursor: null });
  });

  it('opens on Ctrl+K / Cmd+K and closes on Escape', async () => {
    renderPalette();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    const dialog = await screen.findByRole('dialog', { name: /Ricerca rapida/i });
    expect(dialog).toBeInTheDocument();

    const input = screen.getByRole('combobox', { name: /Cerca sezione o preventivo/i });
    expect(input.className).toContain('text-base');

    fireEvent.keyDown(dialog, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('filters sections, supports ArrowDown + Enter navigation, and respects confirmLeave()', async () => {
    renderPalette();
    fireEvent.keyDown(window, { key: 'k', metaKey: true });
    const input = await screen.findByRole('combobox', { name: /Cerca sezione o preventivo/i });

    fireEvent.change(input, { target: { value: 'gdpr' } });
    expect(screen.getByText('GDPR & Privacy')).toBeInTheDocument();

    const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(false);
    setUnsaved('palette-test', true);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(confirmSpy).toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();

    confirmSpy.mockReturnValue(true);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(push).toHaveBeenCalledWith('/admin/gdpr');
    confirmSpy.mockRestore();
  });

  it('searches backend quotes after 300ms debounce and navigates to the selected dossier', async () => {
    jest.useFakeTimers();
    (adminApi.listQuotes as jest.Mock).mockResolvedValue({
      items: [
        {
          project_id: 'proj-42',
          quote_number: 'PRV-2026-0042',
          client_display_name: 'Giulia Verdi',
          status: 'pending_review',
          delivery_status: 'none',
          grand_total: 12400,
          item_count: 8,
          channel: 'chat',
          updated_at: '2026-11-29T10:00:00Z',
          created_at: '2026-11-29T08:00:00Z',
        },
      ],
      next_cursor: null,
    });

    try {
      renderPalette();
      fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
      const input = await screen.findByRole('combobox', { name: /Cerca sezione o preventivo/i });

      fireEvent.change(input, { target: { value: 'PRV-2026-0042' } });
      expect(adminApi.listQuotes).not.toHaveBeenCalled();

      await act(async () => {
        jest.advanceTimersByTime(320);
      });

      await waitFor(() => expect(adminApi.listQuotes).toHaveBeenCalledWith({ q: 'PRV-2026-0042', limit: 6 }));
      const row = await screen.findByText('PRV-2026-0042');
      fireEvent.click(row);
      expect(push).toHaveBeenCalledWith('/admin/quotes/proj-42');
    } finally {
      jest.useRealTimers();
    }
  });

  it('tracks aria-activedescendant, exposes role="group" sections, and clears stale debounced query on short input', async () => {
    jest.useFakeTimers();
    try {
      renderPalette();
      fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
      const input = await screen.findByRole('combobox', { name: /Cerca sezione o preventivo/i });

      // ARIA groups inside listbox + active descendant sync on keyboard navigation
      const groups = screen.getAllByRole('group');
      expect(groups.length).toBeGreaterThanOrEqual(2);
      const firstId = input.getAttribute('aria-activedescendant');
      expect(firstId).toBeTruthy();
      expect(document.getElementById(firstId!)).toHaveAttribute('aria-selected', 'true');

      fireEvent.keyDown(input, { key: 'ArrowDown' });
      const secondId = input.getAttribute('aria-activedescendant');
      expect(secondId).toBeTruthy();
      expect(secondId).not.toBe(firstId);
      expect(document.getElementById(secondId!)).toHaveAttribute('aria-selected', 'true');

      // Clearing below 2 chars must flush debounced state so re-typing does not replay stale query before 300ms
      fireEvent.change(input, { target: { value: 'PRV' } });
      await act(async () => {
        jest.advanceTimersByTime(320);
      });
      await waitFor(() => expect(adminApi.listQuotes).toHaveBeenCalledTimes(1));

      (adminApi.listQuotes as jest.Mock).mockClear();
      fireEvent.change(input, { target: { value: '' } });
      fireEvent.change(input, { target: { value: 'XY' } });
      // Before 300ms elapses, no stale "PRV" call should fire
      expect(adminApi.listQuotes).not.toHaveBeenCalled();
    } finally {
      jest.useRealTimers();
    }
  });
});
