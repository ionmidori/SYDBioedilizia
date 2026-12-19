import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';

import { AdminClientLayout } from '../AdminClientLayout';
import { useAdminKpis, useAdminMe } from '@/hooks/admin/use-admin';
import { useAuth } from '@/hooks/useAuth';
import { AdminApiError } from '@/lib/admin/admin-api';
import { setUnsaved } from '@/lib/admin/unsaved-guard';

jest.mock('@/hooks/useAuth');
jest.mock('@/hooks/admin/use-admin');
const replace = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ replace }), usePathname: () => '/admin/quotes/abc' }));
jest.mock('@/components/ui/ScallopedPageTransition', () => ({
  ScallopedPageTransition: () => <div data-testid="loader" />,
}));

const mockAuth = useAuth as jest.MockedFunction<typeof useAuth>;
const mockMe = useAdminMe as jest.MockedFunction<typeof useAdminMe>;
const mockKpis = useAdminKpis as jest.MockedFunction<typeof useAdminKpis>;

function auth(user: object | null, isInitialized = true) {
  mockAuth.mockReturnValue({ user, isInitialized, logout: jest.fn() } as unknown as ReturnType<typeof useAuth>);
}

function me(state: Record<string, unknown>) {
  mockMe.mockReturnValue({ isPending: false, isError: false, ...state } as unknown as ReturnType<typeof useAdminMe>);
}

function renderShell() {
  return render(
    <AdminClientLayout>
      <p>contenuto riservato</p>
    </AdminClientLayout>,
  );
}

describe('AdminClientLayout', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    setUnsaved('test-editor', false);
    mockKpis.mockReturnValue({ isPending: false, isError: false, data: undefined } as unknown as ReturnType<
      typeof useAdminKpis
    >);
  });

  it('shows nothing of the console until the backend confirms the role', () => {
    auth({ uid: 'u' });
    me({ isPending: true });
    renderShell();
    expect(screen.getByTestId('loader')).toBeInTheDocument();
    expect(screen.queryByText('contenuto riservato')).not.toBeInTheDocument();
  });

  it('sends signed-out visitors home', () => {
    auth(null);
    me({ isPending: true });
    renderShell();
    expect(replace).toHaveBeenCalledWith('/');
    expect(screen.queryByText('contenuto riservato')).not.toBeInTheDocument();
  });

  it('refuses non-admins with an explanation, never the content', () => {
    auth({ uid: 'u' });
    me({ isError: true, error: new AdminApiError(403, 'ADMIN_REQUIRED', 'no') });
    renderShell();
    expect(screen.getByTestId('admin-access-denied')).toHaveTextContent('Accesso riservato');
    expect(screen.queryByText('contenuto riservato')).not.toBeInTheDocument();
  });

  it('asks for a fresh sign-in when the device cannot attest (iPhone), not "reserved area"', () => {
    auth({ uid: 'u' });
    me({
      isError: true,
      error: new AdminApiError(403, 'APP_CHECK_FAILED', 'Recent sign-in required', {
        reason: 'recent_login_required',
      }),
    });
    renderShell();
    const panel = screen.getByTestId('admin-access-denied');
    expect(panel).toHaveTextContent('Accedi di nuovo');
    expect(panel).not.toHaveTextContent('Accesso riservato');
    expect(screen.queryByText('contenuto riservato')).not.toBeInTheDocument();
  });

  it('asks for a fresh sign-in on the dedicated RECENT_LOGIN_REQUIRED code', () => {
    auth({ uid: 'u' });
    me({
      isError: true,
      error: new AdminApiError(403, 'RECENT_LOGIN_REQUIRED', 'Recent sign-in required', {
        reason: 'recent_login_required',
      }),
    });
    renderShell();
    const panel = screen.getByTestId('admin-access-denied');
    expect(panel).toHaveTextContent('Accedi di nuovo');
    expect(panel).not.toHaveTextContent('Accesso riservato');
  });

  it('distinguishes an outage from a denial', () => {
    auth({ uid: 'u' });
    me({ isError: true, error: new AdminApiError(502, 'HTTP_502', 'down') });
    renderShell();
    expect(screen.getByTestId('admin-access-denied')).toHaveTextContent('Console non raggiungibile');
  });

  it('renders the SYD Control shell for a confirmed admin with brand links to /', () => {
    auth({ uid: 'u' });
    me({ data: { uid: 'u', email: 'admin@syd.it', role: 'admin', mfa: false } });
    renderShell();
    expect(screen.getByText('contenuto riservato')).toBeInTheDocument();
    expect(screen.getByTestId('admin-email')).toHaveTextContent('admin@syd.it');
    const brandLinks = screen.getAllByRole('link', { name: 'SYD Control — Torna al sito principale' });
    expect(brandLinks.length).toBeGreaterThanOrEqual(2);
    for (const link of brandLinks) {
      expect(link).toHaveAttribute('href', '/');
    }
  });

  it('links every console section and marks the current one', () => {
    auth({ uid: 'u' });
    me({ data: { uid: 'u', email: 'a@syd.it', role: 'admin', mfa: false } });
    renderShell();
    const nav = screen.getByRole('navigation', { name: 'Sezioni della console' });
    const links = Array.from(nav.querySelectorAll('a')).map((a) => [a.textContent, a.getAttribute('href')]);
    expect(links).toEqual([
      ['Panoramica', '/admin'],
      ['Preventivi', '/admin/quotes'],
      ['Recensioni', '/admin/testimonials'],
      ['Listino prezzi', '/admin/price-book'],
      ['Società', '/admin/company'],
      ['Portfolio', '/admin/portfolio'],
      ['GDPR & Privacy', '/admin/gdpr'],
    ]);
    const preventiviLink = nav.querySelector('a[href="/admin/quotes"]');
    const panoramicaLink = nav.querySelector('a[href="/admin"]');
    expect(preventiviLink).toHaveAttribute('aria-current', 'page');
    expect(panoramicaLink).not.toHaveAttribute('aria-current');
  });

  it('asks before leaving unsaved edits and stays put if the admin says no', () => {
    auth({ uid: 'u' });
    me({ data: { uid: 'u', email: 'a@syd.it', role: 'admin', mfa: false } });
    renderShell();
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(false);
    setUnsaved('test-editor', true);

    const nav = screen.getByRole('navigation', { name: 'Sezioni della console' });
    const priceBookLink = nav.querySelector('a[href="/admin/price-book"]') as HTMLAnchorElement;
    const overviewLink = nav.querySelector('a[href="/admin"]') as HTMLAnchorElement;

    expect(fireEvent.click(priceBookLink)).toBe(false);
    expect(confirm).toHaveBeenCalled();

    confirm.mockReturnValue(true);
    expect(fireEvent.click(priceBookLink)).toBe(true);

    setUnsaved('test-editor', false);
    confirm.mockClear();
    expect(fireEvent.click(overviewLink)).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
    confirm.mockRestore();
  });
});
