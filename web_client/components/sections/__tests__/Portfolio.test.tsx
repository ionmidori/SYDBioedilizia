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

    expect(screen.getByRole('heading', { level: 2, name: /progetti realizzati/i })).toBeInTheDocument();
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
});
