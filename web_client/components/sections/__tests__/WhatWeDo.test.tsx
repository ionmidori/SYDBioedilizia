import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { WhatWeDo } from '../WhatWeDo';
import { activities } from '@/lib/activities-data';

describe('WhatWeDo (minimal material bridge + hairline accordion)', () => {
  it('renders single-fetch straight-cut travertine/oak picture with DatumConnector and caption', () => {
    const { container } = render(<WhatWeDo />);

    const picture = container.querySelector('picture');
    expect(picture).toBeInTheDocument();

    const source = picture?.querySelector('source');
    expect(source).toHaveAttribute('media', '(min-width: 1024px)');
    expect(source).toHaveAttribute('srcset', '/editorial/bio-bridge-desktop.webp');

    const img = picture?.querySelector('img') as HTMLImageElement;
    expect(img).toHaveAttribute('src', '/editorial/bio-bridge-mobile.webp');
    expect(img.style.clipPath).toBe('');
    expect(picture?.getAttribute('style') ?? '').not.toContain('clip-path');

    expect(container.querySelector('[data-datum-variant]')).toBeInTheDocument();
    expect(screen.getByText('Materia, giunto, luce.')).toBeInTheDocument();
    expect(container.querySelector('.ambient-glow')).toBeNull();
  });

  it('renders 6 accessible accordion rows (01-06) toggling aria-expanded and never mentions bioedilizia', async () => {
    const user = userEvent.setup();
    const { container } = render(<WhatWeDo />);

    expect(container.textContent).not.toMatch(/bioedilizia/i);

    const buttons = screen.getAllByRole('button');
    expect(buttons).toHaveLength(activities.length);
    expect(buttons).toHaveLength(6);

    expect(screen.getByText('01')).toBeInTheDocument();
    expect(screen.getByText('06')).toBeInTheDocument();

    const firstBtn = buttons[0];
    const controlsId = firstBtn.getAttribute('aria-controls');
    expect(controlsId).toBeTruthy();

    const initialExpanded = firstBtn.getAttribute('aria-expanded') === 'true';
    await user.click(firstBtn);
    expect(firstBtn).toHaveAttribute('aria-expanded', initialExpanded ? 'false' : 'true');

    // Open second row and verify its description panel is present
    const secondBtn = buttons[1];
    await user.click(secondBtn);
    expect(secondBtn).toHaveAttribute('aria-expanded', 'true');
    const secondPanelId = secondBtn.getAttribute('aria-controls')!;
    expect(document.getElementById(secondPanelId)).toHaveTextContent(activities[1].description);
  });
});
