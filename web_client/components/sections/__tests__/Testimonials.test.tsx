import { render, screen } from '@testing-library/react';
import { Testimonials } from '../Testimonials';

jest.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: { uid: 'u1', isAnonymous: false, displayName: 'Elena' } }),
}));

jest.mock('@/lib/api-client', () => ({
  fetchWithAuth: jest.fn(),
}));

describe('Testimonials (minimal counter-shot + hairline pull-quotes)', () => {
  it('renders testimonials-detail.webp, DatumConnector, hairline quotes without gradient avatars, and review trigger', () => {
    const { container } = render(
      <Testimonials
        initial={[
          { id: 't1', name: 'Chiara Neri', location: 'Roma (EUR)', text: 'Precisione esemplare.', rating: 5 },
        ]}
      />,
    );

    const img = container.querySelector('img');
    expect(img).toHaveAttribute('src', '/editorial/testimonials-detail.webp');

    // Reading order: horizontal line, title, photograph
    const line = container.querySelector('[data-datum-variant="horizontal"]');
    const title = screen.getByRole('heading', { level: 2, name: 'Dicono di noi' });
    expect(line).toBeInTheDocument();
    expect(line!.compareDocumentPosition(title)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(title.compareDocumentPosition(img!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);

    expect(container.querySelector('.ambient-glow')).toBeNull();

    // Zero gradient avatar circles
    expect(container.innerHTML).not.toContain('from-warning');
    expect(container.innerHTML).not.toContain('from-primary');

    expect(screen.getAllByText(/Precisione esemplare/i).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: /lascia una recensione/i })).toBeInTheDocument();
  });
});
