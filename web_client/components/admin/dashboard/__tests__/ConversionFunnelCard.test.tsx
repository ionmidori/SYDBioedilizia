import React from 'react';
import { render, screen } from '@testing-library/react';

import { ConversionFunnelCard } from '../ConversionFunnelCard';

describe('ConversionFunnelCard', () => {
  it('renders funnel steps with counts/percentages, room distribution, and media activity', () => {
    render(
      <ConversionFunnelCard
        funnel={{ drafts: 3, submitted: 10, approved: 6, sent: 4, rejected: 2 }}
        rooms={[
          { room_type: 'Bagno', count: 5 },
          { room_type: 'Cucina', count: 3 },
        ]}
        media={{ photos: 12, renders: 4, videos: 1, links: 2 }}
      />,
    );

    expect(screen.getByText('Bozze')).toBeInTheDocument();
    expect(screen.getByText('Inviati al team')).toBeInTheDocument();
    expect(screen.getByText('Approvati')).toBeInTheDocument();
    expect(screen.getByText('Inviati al cliente')).toBeInTheDocument();
    expect(screen.getByText('60%')).toBeInTheDocument();
    expect(screen.getByText('40%')).toBeInTheDocument();
    expect(screen.getByText(/2 rifiutati/i)).toBeInTheDocument();

    expect(screen.getByText('Bagno')).toBeInTheDocument();
    expect(screen.getByText('Cucina')).toBeInTheDocument();
    expect(screen.getByText(/12 foto/i)).toBeInTheDocument();
    expect(screen.getByText(/4 render/i)).toBeInTheDocument();
    expect(screen.getByText(/1 video/i)).toBeInTheDocument();
  });

  it('handles empty funnel safely without NaN%', () => {
    const { container } = render(
      <ConversionFunnelCard
        funnel={{ drafts: 0, submitted: 0, approved: 0, sent: 0, rejected: 0 }}
        rooms={[]}
        media={{ photos: 0, renders: 0, videos: 0, links: 0 }}
      />,
    );

    expect(container.textContent).not.toContain('NaN');
    expect(screen.getByText(/Nessuna stanza rilevata nel periodo/i)).toBeInTheDocument();
  });
});
