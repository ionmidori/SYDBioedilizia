import React from 'react';
import { render, screen } from '@testing-library/react';
import { PrecisionMeter, precisionTone } from '../PrecisionMeter';

describe('PrecisionMeter', () => {
  it('shows the precision as a meter, with its value in words', () => {
    render(<PrecisionMeter precision={70} canImprove />);

    const meter = screen.getByRole('meter', { name: 'Precisione della stima' });
    expect(meter).toHaveAttribute('aria-valuenow', '70');
    expect(meter).toHaveAttribute('aria-valuemin', '0');
    expect(meter).toHaveAttribute('aria-valuemax', '100');
    expect(screen.getByText('Stima precisa al 70 %')).toBeInTheDocument();
  });

  it('invites to confirm the measures when that can raise it', () => {
    render(<PrecisionMeter precision={70} canImprove />);
    expect(screen.getByText('Conferma le misure per migliorarla.')).toBeInTheDocument();
  });

  it('has no invite when nothing can be confirmed', () => {
    render(<PrecisionMeter precision={70} canImprove={false} />);
    expect(screen.queryByText('Conferma le misure per migliorarla.')).not.toBeInTheDocument();
  });

  it.each([
    [0, 'warning'],
    [49, 'warning'],
    [79, 'warning'],
    [80, 'success'],
    [100, 'success'],
  ] as const)('at %i %% the tone is %s', (precision, tone) => {
    expect(precisionTone(precision)).toBe(tone);
  });

  it('colours a low precision as a warning, not a success', () => {
    render(<PrecisionMeter precision={40} canImprove={false} />);
    expect(screen.getByText('Stima precisa al 40 %')).toHaveClass('text-warning-ink');
  });
});
