import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { MediaDistributionBar } from '@/components/house/MediaDistributionBar';
import type { MediaCategorySlice } from '@/lib/house-readiness';

const SLICES: MediaCategorySlice[] = [
    { type: 'image', label: 'Foto', count: 5, percent: 63, barClass: 'bg-primary', dotClass: 'bg-primary' },
    { type: 'render', label: 'Render 3D', count: 3, percent: 37, barClass: 'bg-accent', dotClass: 'bg-accent' },
];

describe('MediaDistributionBar', () => {
    it('returns null when slices are empty', () => {
        const { container } = render(<MediaDistributionBar slices={[]} />);
        expect(container.firstChild).toBeNull();
    });

    it('renders proportional segments and explicit text legend with counts', () => {
        const { container } = render(<MediaDistributionBar slices={SLICES} />);

        const segments = container.querySelectorAll('[data-testid="media-distribution-segment"]');
        expect(segments).toHaveLength(2);
        expect(segments[0]).toHaveStyle({ width: '63%' });
        expect(segments[1]).toHaveStyle({ width: '37%' });

        expect(screen.getByText('Foto')).toBeInTheDocument();
        expect(screen.getByText('(5)')).toBeInTheDocument();
        expect(screen.getByText('Render 3D')).toBeInTheDocument();
        expect(screen.getByText('(3)')).toBeInTheDocument();
    });

    it('calls onSelectType when a legend item is clicked and reflects aria-pressed', async () => {
        const onSelectType = jest.fn();
        render(
            <MediaDistributionBar
                slices={SLICES}
                activeType="render"
                onSelectType={onSelectType}
            />,
        );

        const renderBtn = screen.getByRole('button', { name: /Render 3D/i });
        const photoBtn = screen.getByRole('button', { name: /Foto/i });

        expect(renderBtn).toHaveAttribute('aria-pressed', 'true');
        expect(photoBtn).toHaveAttribute('aria-pressed', 'false');

        await userEvent.click(photoBtn);
        expect(onSelectType).toHaveBeenCalledWith('image');
    });
});
