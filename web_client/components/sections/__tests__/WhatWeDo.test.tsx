import { act, render, screen } from '@testing-library/react';
import { hydrateRoot, type Root } from 'react-dom/client';
import { renderToString } from 'react-dom/server.node';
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

    expect(container.querySelector('[data-datum-variant]')).toBeNull();
    expect(screen.getByText('Materia')).toBeInTheDocument();
    expect(screen.getByText('Struttura')).toBeInTheDocument();
    expect(screen.getByText('Luce')).toBeInTheDocument();
    expect(container.querySelector('.ambient-glow')).toBeNull();
  });

  it('puts the same photograph, upside down and decorative, behind the method list', () => {
    const { container } = render(<WhatWeDo />);

    const bridgeImg = container.querySelector('[data-material-bridge] img');
    const method = container.querySelector('[data-method]');
    const methodImg = method?.querySelector('img');
    expect(methodImg).toHaveAttribute('src', bridgeImg?.getAttribute('src'));
    expect(methodImg).toHaveAttribute('alt', '');
    expect(methodImg).toHaveClass('-scale-y-100');
    expect(bridgeImg).not.toHaveClass('-scale-y-100');
    // Both pictures have the same height, or they would not join at the edge
    expect(bridgeImg?.closest('.sticky')).toHaveClass('h-stage');
    expect(methodImg?.closest('.sticky')).toHaveClass('h-stage');
    expect(method).toContainElement(screen.getByRole('heading', { level: 2, name: 'Come lavoriamo' }));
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

  it('shows the three words after hydration when the visitor asked for reduced motion', () => {
    const originalMatchMedia = window.matchMedia;
    const setReducedMotion = (reduce: boolean) => {
      window.matchMedia = ((query: string) => ({
        matches: reduce && query.includes('prefers-reduced-motion'),
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
        addListener: () => undefined,
        removeListener: () => undefined,
      })) as unknown as typeof window.matchMedia;
    };
    const container = document.createElement('div');
    document.body.appendChild(container);
    let root: Root | undefined;

    try {
      // The server cannot know the preference: its HTML is always the animated version.
      setReducedMotion(false);
      container.innerHTML = renderToString(<WhatWeDo />);
      setReducedMotion(true);
      const onRecoverableError = jest.fn();
      act(() => {
        root = hydrateRoot(container, <WhatWeDo />, { onRecoverableError });
      });

      expect(onRecoverableError).not.toHaveBeenCalled();
      const bridge = container.querySelector<HTMLElement>('[data-material-bridge]');
      expect(bridge?.style.minHeight).toBe('');
      expect(bridge).not.toHaveClass('min-h-[280svh]');
      for (const word of ['Materia', 'Struttura', 'Luce']) {
        const element = screen.getByText(word);
        expect(element.style.opacity).toBe('');
        expect(element).not.toHaveClass('absolute');
      }
    } finally {
      act(() => root?.unmount());
      container.remove();
      window.matchMedia = originalMatchMedia;
    }
  });
});
