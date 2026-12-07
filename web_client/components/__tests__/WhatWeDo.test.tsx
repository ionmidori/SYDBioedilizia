import { render, screen } from '@testing-library/react';
import { WhatWeDo } from '@/components/sections/WhatWeDo';
import { activities } from '@/lib/activities-data';

describe('WhatWeDo invariants', () => {
  it('renders the section heading as the region label on #cosa-facciamo', () => {
    render(<WhatWeDo />);

    const region = screen.getByRole('region', { name: /come lavoriamo/i });
    expect(region).toHaveAttribute('id', 'cosa-facciamo');
  });

  it('lists all six activities in order with full descriptions never truncated', () => {
    const { container } = render(<WhatWeDo />);

    const items = Array.from(container.querySelector('ol')?.children ?? []);
    expect(items).toHaveLength(activities.length);

    activities.forEach((activity, index) => {
      const item = items[index] as HTMLElement;
      expect(item).toHaveTextContent(activity.title);
      const description = item.querySelector('p');
      expect(description).toHaveTextContent(activity.description);
      expect(description?.className ?? '').not.toMatch(/line-clamp/);
    });
  });

  it('renders no hidden script-set inline opacity/transform state on accordion items', () => {
    const { container } = render(<WhatWeDo />);

    Array.from(container.querySelectorAll('ol > li')).forEach((item) => {
      const el = item as HTMLElement;
      expect(el.style.opacity).toBe('');
      expect(el.style.transform).toBe('');
    });
  });
});
