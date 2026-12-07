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
    expect(source).toHaveAttribute('media', '(min-width: 1024px)');
    expect(source).toHaveAttribute('srcset', '/editorial/hero-minimal-desktop.webp');

    const img = picture?.querySelector('img');
    expect(img).toHaveAttribute('src', '/editorial/hero-minimal-mobile.webp');
    expect(img).toHaveAttribute('fetchpriority', 'high');
    expect(img?.getAttribute('alt')?.trim().length).toBeGreaterThan(10);
  });

  it('renders DatumConnector, one primary CTA calling openChat, and one #portfolio anchor link', async () => {
    const user = userEvent.setup();
    const { container } = render(<Hero />);

    expect(container.querySelector('[data-datum-variant]')).toBeInTheDocument();

    const buttons = screen.getAllByRole('button');
    expect(buttons).toHaveLength(1);
    expect(buttons[0]).toHaveAccessibleName(/inizia il progetto|richiedi un preventivo/i);

    await user.click(buttons[0]);
    expect(openChat).toHaveBeenCalledTimes(1);
    expect(openChat).toHaveBeenCalledWith(expect.stringMatching(/ristrutturazione|progettare|preventivo/i));

    const portfolioLink = screen.getByRole('link', { name: /vedi i nostri progetti/i });
    expect(portfolioLink).toHaveAttribute('href', '#portfolio');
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
