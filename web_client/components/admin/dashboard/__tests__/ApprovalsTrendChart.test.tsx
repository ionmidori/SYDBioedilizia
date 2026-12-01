import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';

import { ApprovalsTrendChart } from '../ApprovalsTrendChart';
import type { KpiSeriesPoint } from '@/types/admin-content';

const SERIES: KpiSeriesPoint[] = [
  { bucket_start: '2026-11-16', label: '16 Nov', submitted_count: 4, approved_count: 2, approved_value: 14500 },
  { bucket_start: '2026-11-23', label: '23 Nov', submitted_count: 6, approved_count: 4, approved_value: 28000 },
  { bucket_start: '2026-11-30', label: '30 Nov', submitted_count: 3, approved_count: 1, approved_value: 8200 },
];

describe('ApprovalsTrendChart', () => {
  it('renders Valore € by default, switches to Volume, and updates accessible summary on focus/hover', () => {
    render(<ApprovalsTrendChart series={SERIES} />);

    const valueBtn = screen.getByRole('button', { name: 'Valore €' });
    const volumeBtn = screen.getByRole('button', { name: 'Volume' });
    expect(valueBtn).toHaveAttribute('aria-pressed', 'true');
    expect(volumeBtn).toHaveAttribute('aria-pressed', 'false');
    expect(valueBtn.className).toContain('min-h-11');

    const secondBar = screen.getByRole('button', { name: /23 Nov/i });
    fireEvent.focus(secondBar);
    expect(screen.getByTestId('trend-chart-focus-ring')).toHaveAttribute('stroke', 'var(--role-ring)');
    const liveSummary = screen.getByTestId('trend-chart-tooltip');
    expect(liveSummary).toHaveTextContent('23 Nov');
    expect(liveSummary).toHaveTextContent('4 approvati');
    expect(liveSummary).toHaveTextContent(/28\.000/);

    fireEvent.blur(secondBar);
    expect(screen.queryByTestId('trend-chart-focus-ring')).not.toBeInTheDocument();

    fireEvent.click(volumeBtn);
    expect(volumeBtn).toHaveAttribute('aria-pressed', 'true');
    expect(valueBtn).toHaveAttribute('aria-pressed', 'false');
  });

  it('calls onSelectBucket on click and Enter key', () => {
    const onSelect = jest.fn();
    render(<ApprovalsTrendChart series={SERIES} onSelectBucket={onSelect} />);

    const firstBar = screen.getByRole('button', { name: /16 Nov/i });
    fireEvent.click(firstBar);
    expect(onSelect).toHaveBeenCalledWith(SERIES[0]);

    const thirdBar = screen.getByRole('button', { name: /30 Nov/i });
    fireEvent.keyDown(thirdBar, { key: 'Enter' });
    expect(onSelect).toHaveBeenCalledWith(SERIES[2]);
  });

  it('exposes an sr-only data table and handles all-zero series cleanly without NaN SVG coords', () => {
    const zeroSeries: KpiSeriesPoint[] = [
      { bucket_start: '2026-11-23', label: '23 Nov', submitted_count: 0, approved_count: 0, approved_value: 0 },
      { bucket_start: '2026-11-30', label: '30 Nov', submitted_count: 0, approved_count: 0, approved_value: 0 },
    ];
    const { container } = render(<ApprovalsTrendChart series={zeroSeries} />);

    const table = screen.getByRole('table', { name: /Dati andamento preventivi/i });
    expect(table.querySelectorAll('tbody tr')).toHaveLength(2);
    expect(container.innerHTML).not.toContain('NaN');
    expect(screen.getByText(/Nessun movimento registrato nel periodo/i)).toBeInTheDocument();
  });

  it('deduplicates integer Y-axis ticks in Volume mode when max count is 1 or 2', () => {
    const lowVolumeSeries: KpiSeriesPoint[] = [
      { bucket_start: '2026-11-23', label: '23 Nov', submitted_count: 1, approved_count: 1, approved_value: 2000 },
      { bucket_start: '2026-11-30', label: '30 Nov', submitted_count: 2, approved_count: 1, approved_value: 3000 },
    ];
    const { container } = render(<ApprovalsTrendChart series={lowVolumeSeries} />);
    fireEvent.click(screen.getByRole('button', { name: 'Volume' }));

    const yTickTexts = Array.from(container.querySelectorAll('svg g > text[text-anchor="end"]')).map((n) =>
      n.textContent?.trim(),
    );
    expect(yTickTexts).toEqual(['0', '1', '2']);
  });
});
