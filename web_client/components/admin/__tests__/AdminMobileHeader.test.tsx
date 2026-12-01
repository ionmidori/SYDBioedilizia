import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { AdminMobileHeader } from '../AdminMobileHeader';
import { AdminShellProvider } from '../AdminShellContext';
import { useAdminKpis } from '@/hooks/admin/use-admin';
import { useAuth } from '@/hooks/useAuth';
import { setUnsaved } from '@/lib/admin/unsaved-guard';

jest.mock('@/hooks/useAuth');
jest.mock('@/hooks/admin/use-admin');
let mockPath = '/admin';
jest.mock('next/navigation', () => ({ usePathname: () => mockPath }));

const mockAuth = useAuth as jest.MockedFunction<typeof useAuth>;
const mockKpis = useAdminKpis as jest.MockedFunction<typeof useAdminKpis>;
const ADMIN_ME = { uid: 'u1', email: 'admin@syd.it', role: 'admin', mfa: true } as const;

function renderMobile() {
  return render(
    <AdminShellProvider>
      <AdminMobileHeader me={ADMIN_ME} />
    </AdminShellProvider>,
  );
}

describe('AdminMobileHeader (Mobile 1)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockPath = '/admin';
    setUnsaved('mobile-test', false);
    mockAuth.mockReturnValue({ logout: jest.fn() } as unknown as ReturnType<typeof useAuth>);
    mockKpis.mockReturnValue({
      data: {
        by_status: { pending_review: 2, in_review: 1 },
        testimonials: { pending: 2, approved: 0, rejected: 0 },
      },
    } as unknown as ReturnType<typeof useAdminKpis>);
  });

  it('links SYD Control brand to / and guards with confirmLeave()', () => {
    renderMobile();
    const brandLink = screen.getByRole('link', { name: 'SYD Control — Torna al sito principale' });
    expect(brandLink).toHaveAttribute('href', '/');

    const confirmSpy = jest.spyOn(window, 'confirm').mockReturnValue(false);
    setUnsaved('mobile-test', true);
    expect(fireEvent.click(brandLink)).toBe(false);
    expect(confirmSpy).toHaveBeenCalled();
    confirmSpy.mockRestore();
  });

  it('renders the 2-item top segmented control (Panoramica, Preventivi) with min-h-11 and Recensioni + secondary sections in Menu dropdown', async () => {
    const user = userEvent.setup();
    renderMobile();

    const seg = screen.getByRole('navigation', { name: 'Sezioni principali mobile' });
    expect(seg.className).toContain('grid-cols-2');
    const links = Array.from(seg.querySelectorAll('a'));
    expect(links.map((a) => a.getAttribute('href'))).toEqual(['/admin', '/admin/quotes']);
    for (const link of links) {
      expect(link.className).toContain('min-h-11');
    }

    await user.click(screen.getByRole('button', { name: /Menu/i }));
    const reviewsItem = await screen.findByRole('menuitem', { name: /Recensioni/i });
    expect(reviewsItem).toBeInTheDocument();
    expect(reviewsItem).toHaveTextContent('2');
    expect(screen.getByRole('menuitem', { name: /Listino prezzi/i })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Società/i })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Portfolio/i })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /GDPR & Privacy/i })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Torna al sito/i })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Esci/i })).toBeInTheDocument();
  });

  it('shows a compact back link to /admin/quotes on a quote dossier route', () => {
    mockPath = '/admin/quotes/proj-1';
    renderMobile();
    const back = screen.getByRole('link', { name: /Preventivi/i });
    expect(back).toHaveAttribute('href', '/admin/quotes');
  });
});
