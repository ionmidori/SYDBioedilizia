import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';

import { AdminDesktopHeader } from '../AdminDesktopHeader';
import { AdminShellProvider } from '../AdminShellContext';
import { AdminSidebar } from '../AdminSidebar';
import { useAdminKpis } from '@/hooks/admin/use-admin';
import { useAuth } from '@/hooks/useAuth';
import { setUnsaved } from '@/lib/admin/unsaved-guard';

jest.mock('@/hooks/useAuth');
jest.mock('@/hooks/admin/use-admin');
let mockPath = '/admin/quotes/abc';
jest.mock('next/navigation', () => ({ usePathname: () => mockPath }));

const mockAuth = useAuth as jest.MockedFunction<typeof useAuth>;
const mockKpis = useAdminKpis as jest.MockedFunction<typeof useAdminKpis>;

const ADMIN_ME = { uid: 'u1', email: 'admin@syd.it', role: 'admin', mfa: true } as const;

function renderSidebar() {
  return render(
    <AdminShellProvider>
      <AdminSidebar me={ADMIN_ME} />
    </AdminShellProvider>,
  );
}

describe('AdminSidebar', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockPath = '/admin/quotes/abc';
    document.cookie = 'syd_admin_sidebar=0; path=/';
    setUnsaved('sidebar-test', false);
    mockAuth.mockReturnValue({ logout: jest.fn() } as unknown as ReturnType<typeof useAuth>);
    mockKpis.mockReturnValue({
      data: {
        by_status: { pending_review: 3, in_review: 2 },
        testimonials: { pending: 4, approved: 1, rejected: 0 },
        gdpr_health: { incomplete_erasure_jobs: 1, last_lifecycle_run_at: null, last_lifecycle_status: null },
      },
    } as unknown as ReturnType<typeof useAdminKpis>);
  });

  it('links the SYD Control brand to / and guards navigation with confirmLeave()', () => {
    renderSidebar();
    const brandLink = screen.getByRole('link', { name: 'SYD Control — Torna al sito principale' });
    expect(brandLink).toHaveAttribute('href', '/');

    const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(false);
    setUnsaved('sidebar-test', true);
    expect(fireEvent.click(brandLink)).toBe(false);
    expect(confirmSpy).toHaveBeenCalled();

    confirmSpy.mockReturnValue(true);
    expect(fireEvent.click(brandLink)).toBe(true);
    confirmSpy.mockRestore();
  });

  it('toggles between w-60 and w-[72px] on Cmd/Ctrl+B', () => {
    renderSidebar();
    const aside = screen.getByLabelText('Navigazione SYD Control');
    expect(aside.className).toContain('w-60');

    fireEvent.keyDown(window, { key: 'b', ctrlKey: true });
    expect(aside.className).toContain('w-[72px]');

    fireEvent.keyDown(window, { key: 'b', metaKey: true });
    expect(aside.className).toContain('w-60');
  });

  it('renders live badges for Preventivi and Recensioni when > 0 and hides them when 0', () => {
    const { rerender } = renderSidebar();
    const nav = screen.getByRole('navigation', { name: 'Sezioni della console' });
    expect(nav).toHaveTextContent('Preventivi');
    expect(nav).toHaveTextContent('5'); // 3 + 2
    expect(nav).toHaveTextContent('Recensioni');
    expect(nav).toHaveTextContent('4');
    expect(screen.getByTestId('sidebar-gdpr-alert')).toBeInTheDocument();

    mockKpis.mockReturnValue({
      data: {
        by_status: { pending_review: 0, in_review: 0 },
        testimonials: { pending: 0, approved: 1, rejected: 0 },
        gdpr_health: { incomplete_erasure_jobs: 0, last_lifecycle_run_at: null, last_lifecycle_status: null },
      },
    } as unknown as ReturnType<typeof useAdminKpis>);

    rerender(
      <AdminShellProvider>
        <AdminSidebar me={ADMIN_ME} />
      </AdminShellProvider>,
    );
    expect(screen.queryByTestId('sidebar-badge-quotes')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sidebar-badge-testimonials')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sidebar-gdpr-alert')).not.toBeInTheDocument();
  });

  it('keeps navigation working even if /kpis errors', () => {
    mockKpis.mockReturnValue({
      isError: true,
      data: undefined,
    } as unknown as ReturnType<typeof useAdminKpis>);
    renderSidebar();
    expect(screen.getByRole('navigation', { name: 'Sezioni della console' })).toBeInTheDocument();
    expect(screen.getByTestId('admin-email')).toHaveTextContent('admin@syd.it');
  });

  it('AdminDesktopHeader queue badge uses high-contrast bg-primary-hover (WCAG AA)', () => {
    mockPath = '/admin';
    render(
      <AdminShellProvider>
        <AdminDesktopHeader />
      </AdminShellProvider>,
    );
    const cta = screen.getByRole('link', { name: /Lavora coda/i });
    expect(cta.innerHTML).toContain('bg-primary-hover');
    expect(cta.innerHTML).not.toContain('bg-surface/20');
  });
});
