import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Services } from '../Services';
import { SEED_COMPANY_INFO } from '@/lib/company-info/seed';
import { openChat } from '@/lib/chat-events';

const push = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
}));

let mockUser: { isAnonymous: boolean } | null = null;
jest.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: mockUser }),
}));

jest.mock('@/components/auth/AuthDialog', () => ({
  AuthDialog: ({ open }: { open: boolean }) => (open ? <div role="dialog" aria-label="login" /> : null),
}));

jest.mock('@/lib/chat-events', () => ({
  openChat: jest.fn(),
}));

describe('Services (minimal architectural diptych)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockUser = null;
  });

  it('returns null when items is empty', () => {
    const { container } = render(<Services items={[]} />);
    expect(container.firstChild).toBeNull();
  });

  it('renders services-detail.webp, DatumConnector, numbered hairline rows, and zero glow blobs', () => {
    const { container } = render(<Services items={SEED_COMPANY_INFO.home_services} />);

    const img = container.querySelector('img');
    expect(img).toHaveAttribute('src', '/editorial/services-detail.webp');
    expect(container.querySelector('[data-datum-variant]')).toBeInTheDocument();
    expect(container.querySelector('.ambient-glow')).toBeNull();

    expect(screen.getByText('01')).toBeInTheDocument();
    expect(screen.getByText('02')).toBeInTheDocument();
  });

  it('triggers openChat for chat rows and AuthDialog or /dashboard for dashboard rows', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<Services items={SEED_COMPANY_INFO.home_services} />);

    const chatItem = SEED_COMPANY_INFO.home_services.find((s) => s.action === 'chat')!;
    const dashboardItem = SEED_COMPANY_INFO.home_services.find((s) => s.action === 'dashboard')!;

    await user.click(screen.getByRole('button', { name: new RegExp(chatItem.title, 'i') }));
    expect(openChat).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: new RegExp(dashboardItem.title, 'i') }));
    expect(screen.getByRole('dialog', { name: 'login' })).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();

    mockUser = { isAnonymous: false };
    rerender(<Services items={SEED_COMPANY_INFO.home_services} />);
    await user.click(screen.getByRole('button', { name: new RegExp(dashboardItem.title, 'i') }));
    expect(push).toHaveBeenCalledWith('/dashboard');
  });
});
