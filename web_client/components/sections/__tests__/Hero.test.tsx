import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Hero } from '../Hero';
import { openChat } from '@/lib/chat-events';

jest.mock('@/lib/chat-events', () => ({
  openChat: jest.fn(),
}));

describe('Hero (minimal architectural monograph)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('renders a single h1 preserving BrandLogo and SYD Bioedilizia accessible text', () => {
    render(<Hero />);

    const headings = screen.getAllByRole('heading', { level: 1 });
    expect(headings).toHaveLength(1);
    expect(headings[0]).toHaveTextContent(/SYD Bioedilizia/i);
    expect(headings[0].querySelector('svg')).toBeInTheDocument();
  });

  it('uses a responsive picture with single-fetch media query and high fetchPriority', () => {
    const { container } = render(<Hero />);

    const picture = container.querySelector('picture');
    expect(picture).toBeInTheDocument();

    const source = picture?.querySelector('source');
    expect(source).toHaveAttribute('media', '(min-width: 1024px), (orientation: landscape)');
    expect(source).toHaveAttribute('srcset', '/editorial/hero-minimal-desktop.webp');

    const img = picture?.querySelector('img');
    expect(img).toHaveAttribute('src', '/editorial/hero-minimal-mobile-tall.webp');
    expect(img).toHaveAttribute('fetchpriority', 'high');
    expect(img?.getAttribute('alt')?.trim().length).toBeGreaterThan(10);
  });

  it('renders DatumConnector and a single CTA calling openChat, with no link under the chat toggle', async () => {
    const user = userEvent.setup();
    const { container } = render(<Hero />);

    expect(container.querySelector('[data-datum-variant]')).toBeInTheDocument();

    const buttons = screen.getAllByRole('button');
    expect(buttons).toHaveLength(1);
    expect(buttons[0]).toHaveAccessibleName(/inizia il progetto|richiedi un preventivo/i);

    await user.click(buttons[0]);
    expect(openChat).toHaveBeenCalledTimes(1);
    expect(openChat).toHaveBeenCalledWith(expect.stringMatching(/ristrutturazione|progettare|preventivo/i));

    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('keeps white texts over a light veil, never a black band', () => {
    const { container } = render(<Hero />);
    const veil = container.querySelector('[data-hero-veil]') as HTMLElement;
    const opacities = [...veil.className.matchAll(/(?:from|via)-shade(?:\/(\d+))?(?=\s|$)/g)].map((match) =>
      Number(match[1] ?? 100),
    );
    expect(opacities.length).toBeGreaterThan(0);
    expect(Math.max(...opacities)).toBeLessThanOrEqual(50);
    // On portrait phones the photo reaches the bottom edge and its own shadow is enough
    expect(veil).toHaveClass('max-lg:portrait:hidden');
    expect(container.querySelector('picture img')).toHaveClass('max-lg:portrait:bottom-0');
    expect(screen.getByText(/Bozza di preventivo e render 3D/)).toHaveClass('text-on-scrim');
    expect(screen.getByRole('button', { name: /Inizia il progetto/ })).toHaveClass('text-on-scrim');
  });

  it('removes legacy glow blobs, pulsing badge, stat counters, 3D chrome, and embedded #portfolio', () => {
    const { container } = render(<Hero />);

    expect(container.querySelector('.ambient-glow')).not.toBeInTheDocument();
    expect(container.querySelector('.animate-ping')).not.toBeInTheDocument();
    expect(screen.queryByText(/Progetti Completati/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/VIEWS 01/i)).not.toBeInTheDocument();
    expect(container.querySelector('#portfolio')).not.toBeInTheDocument();
  });
});
