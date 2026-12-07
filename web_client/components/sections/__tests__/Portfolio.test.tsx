import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Portfolio } from '../Portfolio';
import type { PortfolioItem } from '@/lib/portfolio';

const PROJECT: PortfolioItem = {
  id: 'real-1',
  title: 'Residenza Aventino',
  category: 'Ristrutturazione',
  location: 'Roma, Aventino',
  image: 'https://storage.googleapis.com/syd-test/aventino.webp',
  description: 'Restauro integrale con travertino romano e falegnameria su misura.',
  stats: { area: '110 mq', duration: '75 giorni', budget: '' },
};

describe('Portfolio (dedicated minimal section)', () => {
  it('renders monumental heading, link to /progetti, RowArrow controls, and zero category filters', () => {
    render(<Portfolio initial={[PROJECT]} />);

    expect(screen.getByRole('heading', { level: 2, name: /progetti in evidenza/i })).toBeInTheDocument();
    const archiveLink = screen.getByRole('link', { name: /tutti i progetti/i });
    expect(archiveLink).toHaveAttribute('href', '/progetti');

    expect(screen.getByRole('button', { name: 'Progetti precedenti' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Progetti successivi' })).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Filtra per categoria' })).not.toBeInTheDocument();
  });

  it('preserves PRODUCT.md photo-only cards where description expands on click', async () => {
    const user = userEvent.setup();
    render(<Portfolio initial={[PROJECT]} />);

    // No card-level headings or stats text exposed below photos
    expect(screen.queryByRole('heading', { level: 3 })).not.toBeInTheDocument();
    expect(screen.queryByText('110 mq')).not.toBeInTheDocument();
    expect(screen.queryByText('Roma, Aventino')).not.toBeInTheDocument();

    const cards = screen.getAllByRole('button', {
      name: /Residenza Aventino, Roma, Aventino\. Mostra la descrizione\./i,
    });
    expect(cards[0]).toHaveAttribute('aria-expanded', 'false');

    await user.click(cards[0]);
    expect(cards[0]).toHaveAttribute('aria-expanded', 'true');
  });

  it('prevents scroll anchoring and resets desktop scrollLeft to 0 when real projects hydrate after initial empty render', async () => {
    const originalFetch = global.fetch;
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => [PROJECT],
    });

    try {
      const { container } = render(<Portfolio initial={[]} />);
      const row = container.querySelector('[data-portfolio-row]') as HTMLElement;
      expect(row.className).toContain('[overflow-anchor:none]');

      row.scrollLeft = 420;
      await screen.findAllByAltText(/Residenza Aventino/i);
      expect(row.scrollLeft).toBe(0);
    } finally {
      global.fetch = originalFetch;
    }
  });

  it('renders an architectural plate counter (01 / 06), hairline ticks, and concise editorial subtitle without UI-instruction copy', () => {
    const { container } = render(<Portfolio initial={[PROJECT]} />);

    expect(screen.getByText('01 / 06')).toBeInTheDocument();
    expect(container.querySelector('[data-indicator-variant="ticks"]')).toBeInTheDocument();
    expect(screen.queryByText(/clicca su una fotografia/i)).not.toBeInTheDocument();
  });

  it('disables autoplay on the mobile gallery so no viewport autoplay observer mounts', () => {
    const observers = ((global as unknown as {
      __intersectionObservers?: Array<{ options?: { root?: unknown }; elements: Set<Element> }>;
    }).__intersectionObservers = []);

    render(<Portfolio initial={[PROJECT]} />);
    const rail = screen.getByRole('region', { name: 'Galleria dei progetti' });

    // SnapRail mounts a viewport-rooted observer (root == null) on the rail ONLY when autoPlay is enabled.
    const railAutoplayObservers = observers.filter((o) => !o.options?.root && o.elements.has(rail));
    expect(railAutoplayObservers).toHaveLength(0);
  });
});
