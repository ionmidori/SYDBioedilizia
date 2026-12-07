import { render } from '@testing-library/react';
import { SEED_COMPANY_INFO } from '@/lib/company-info/seed';

jest.mock('@/lib/portfolio/server', () => ({
  getPortfolio: jest.fn().mockResolvedValue([
    {
      id: 'real-1',
      title: 'Casa Test',
      category: 'Bagno',
      location: 'Roma',
      image: 'https://storage.googleapis.com/syd-test/real.webp',
      description: 'Descrizione reale.',
      stats: { area: '70 mq', duration: '45 giorni', budget: '' },
    },
  ]),
}));

jest.mock('@/lib/company-info/server', () => ({
  getCompanyInfo: jest.fn().mockResolvedValue({
    ...SEED_COMPANY_INFO,
    sections: [
      ...SEED_COMPANY_INFO.sections,
      {
        slug: 'social',
        title: 'Social',
        order: 99,
        blocks: [{ type: 'ul', items: ['Instagram: @syd_test'] }],
      },
    ],
  }),
}));

jest.mock('@/lib/testimonials/server', () => ({
  getTestimonials: jest.fn().mockResolvedValue([]),
}));

jest.mock('@/components/sections/Navbar', () => ({
  Navbar: () => <div data-home-section="Navbar" />,
}));
jest.mock('@/components/sections/Hero', () => ({
  Hero: () => <div data-home-section="Hero" />,
}));
jest.mock('@/components/home/CantiereStories', () => ({
  CantiereStories: () => <div data-home-section="CantiereStories" />,
}));
jest.mock('@/components/home/ScrollSequenceCanvas', () => ({
  ScrollSequenceCanvas: () => <div data-home-section="ScrollSequenceCanvas" />,
}));
jest.mock('@/components/sections/Services', () => ({
  Services: () => <div data-home-section="Services" />,
}));
jest.mock('@/components/sections/WhatWeDo', () => ({
  WhatWeDo: () => <div data-home-section="WhatWeDo" />,
}));
jest.mock('@/components/sections/Portfolio', () => ({
  Portfolio: () => <div data-home-section="Portfolio" />,
}));
jest.mock('@/components/sections/Testimonials', () => ({
  Testimonials: () => <div data-home-section="Testimonials" />,
}));
jest.mock('@/components/sections/Footer', () => ({
  Footer: () => <div data-home-section="Footer" />,
}));
jest.mock('@/components/chat/ChatWidget', () => ({
  __esModule: true,
  default: () => <div data-home-section="ChatWidget" />,
}));

import Home from '../page';

describe('Home page composition', () => {
  it('renders the 7 editorial sections in exact spec order without hero-services-marble', async () => {
    const element = await Home();
    const { container } = render(element);

    expect(container.querySelector('.hero-services-marble')).toBeNull();

    const ordered = Array.from(container.querySelectorAll('[data-home-section]')).map((el) =>
      el.getAttribute('data-home-section'),
    );

    expect(ordered).toEqual([
      'Navbar',
      'Hero',
      'CantiereStories',
      'ScrollSequenceCanvas',
      'Services',
      'WhatWeDo',
      'Portfolio',
      'Testimonials',
      'Footer',
      'ChatWidget',
    ]);
  });
});
