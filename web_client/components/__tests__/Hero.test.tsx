import { render, screen } from '@testing-library/react';
import { Hero } from '@/components/sections/Hero';

describe('Hero invariants', () => {
  it('uses photography instead of an intro video and does not embed #portfolio', () => {
    const { container } = render(<Hero />);

    expect(container.querySelector('video')).toBeNull();
    expect(container.querySelector('picture')).toBeInTheDocument();
    expect(container.querySelector('#portfolio')).toBeNull();
  });

  it('keeps a single h1 with BrandLogo horizontal variant and flat heading outline', () => {
    render(<Hero />);

    const h1 = screen.getByRole('heading', { level: 1 });
    expect(h1).toHaveTextContent(/SYD Bioedilizia/i);
    expect(h1.querySelector('svg[data-variant="horizontal"]')).toBeInTheDocument();
    expect(screen.queryAllByRole('heading', { level: 2 })).toHaveLength(0);
    expect(screen.queryAllByRole('heading', { level: 3 })).toHaveLength(0);
    expect(screen.queryAllByRole('heading', { level: 4 })).toHaveLength(0);
  });

  it('uses overflow-clip rather than overflow-hidden so anchors never scroll the hero box', () => {
    render(<Hero />);

    const hero = screen.getByRole('heading', { level: 1 }).closest('section');
    expect(hero).toHaveClass('overflow-clip');
    expect(hero).not.toHaveClass('overflow-hidden');
  });

  it('does not include legacy "in maniera tradizionale o in bioedilizia" phrasing', () => {
    render(<Hero />);

    expect(screen.queryByText(/in maniera tradizionale o in bioedilizia/i)).not.toBeInTheDocument();
  });
});
