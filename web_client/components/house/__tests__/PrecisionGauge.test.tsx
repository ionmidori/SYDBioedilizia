import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { PrecisionGauge } from '@/components/house/PrecisionGauge';

describe('PrecisionGauge', () => {
    it('renders percentage, accessible role/label, and Alta affidabilità badge for >= 80', () => {
        render(<PrecisionGauge precision={82} subtitle="3 stanze con misure e foto" />);

        expect(screen.getByRole('img', { name: 'Precisione della stima: 82%' })).toBeInTheDocument();
        expect(screen.getByText('82%')).toHaveClass('tabular-nums');
        expect(screen.getByText('Alta affidabilità')).toBeInTheDocument();
        expect(screen.getByText('3 stanze con misure e foto')).toBeInTheDocument();
    });

    it('maps medium (50-79) and low (<50) precision ranges to semantic Italian labels', () => {
        const { rerender } = render(<PrecisionGauge precision={65} />);
        expect(screen.getByText('Media affidabilità')).toBeInTheDocument();

        rerender(<PrecisionGauge precision={35} />);
        expect(screen.getByText('In raccolta')).toBeInTheDocument();
    });

    it('clamps out-of-range values to 0..100', () => {
        const { rerender } = render(<PrecisionGauge precision={-10} />);
        expect(screen.getByRole('img', { name: 'Precisione della stima: 0%' })).toBeInTheDocument();
        expect(screen.getByText('0%')).toBeInTheDocument();

        rerender(<PrecisionGauge precision={140} />);
        expect(screen.getByRole('img', { name: 'Precisione della stima: 100%' })).toBeInTheDocument();
        expect(screen.getByText('100%')).toBeInTheDocument();
    });

    it('handles null or undefined precision gracefully without NaN', () => {
        render(<PrecisionGauge precision={null} />);

        expect(screen.getByText('—')).toBeInTheDocument();
        expect(screen.getByText('Precisione in calcolo')).toBeInTheDocument();
        expect(screen.queryByText(/NaN/)).not.toBeInTheDocument();
    });

    it('applies motion-reduce:transition-none on the progress arc', () => {
        const { container } = render(<PrecisionGauge precision={80} />);
        const progressCircle = container.querySelector('[data-testid="precision-gauge-arc"]');
        expect(progressCircle).toBeInTheDocument();
        expect(progressCircle).toHaveClass('motion-reduce:transition-none');
    });
});
