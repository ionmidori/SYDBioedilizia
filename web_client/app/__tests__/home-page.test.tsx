import { render } from '@testing-library/react';
import Home from '@/app/page';
import { SEED_COMPANY_INFO } from '@/lib/company-info/seed';
import { getCompanyInfo } from '@/lib/company-info/server';
import { getTestimonials } from '@/lib/testimonials/server';
import { SITE_URL } from '@/lib/site';
import type { CompanyInfo } from '@/types/company-info';

jest.mock('@/lib/company-info/server', () => ({ getCompanyInfo: jest.fn() }));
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
jest.mock('@/lib/testimonials/server', () => ({
  getTestimonials: jest.fn().mockResolvedValue([
    { id: 't-ssr', name: 'Paola Bianchi', location: 'Roma (Testaccio)', text: 'Lavoro ottimo.', rating: 5 },
  ]),
}));

jest.mock('@/components/sections/Navbar', () => ({
  Navbar: () => <div data-home-section="Navbar" />,
}));
jest.mock('@/components/sections/Hero', () => ({
  Hero: ({ stories }: { stories?: React.ReactNode }) => (
    <div data-home-section="Hero">{stories}</div>
  ),
}));
jest.mock('@/components/home/CantiereStories', () => ({
  CantiereStories: () => <div data-home-section="CantiereStories" />,
}));
jest.mock('@/components/home/ScrollSequenceCanvas', () => ({
  ScrollSequenceCanvas: () => <div data-home-section="ScrollSequenceCanvas" />,
}));
jest.mock('@/components/sections/Services', () => ({
  Services: ({ items }: { items: unknown[] }) => (
    <div data-home-section="Services" data-cards={items.length} />
  ),
}));
jest.mock('@/components/sections/WhatWeDo', () => ({
  WhatWeDo: () => <div data-home-section="WhatWeDo" />,
}));
jest.mock('@/components/sections/Portfolio', () => ({
  Portfolio: ({ initial = [] }: { initial?: unknown[] }) => (
    <div data-home-section="Portfolio" data-portfolio={initial.length} />
  ),
}));
jest.mock('@/components/sections/Testimonials', () => ({
  Testimonials: ({ initial = [] }: { initial?: unknown[] }) => (
    <div data-home-section="Testimonials" data-testimonials={initial.length} />
  ),
}));
jest.mock('@/components/sections/Footer', () => ({
  Footer: () => <div data-home-section="Footer" />,
}));
jest.mock('@/components/chat/ChatWidget', () => ({
  __esModule: true,
  default: () => <div data-home-section="ChatWidget" />,
}));

async function renderHome(info: CompanyInfo) {
  (getCompanyInfo as jest.Mock).mockResolvedValue(info);
  return render(await Home());
}

describe('home page', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('renders the 7 editorial sections in exact spec order without hero-services-marble', async () => {
    const { container } = await renderHome(SEED_COMPANY_INFO);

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

  it('describes the business of the company info in its JSON-LD', async () => {
    const { container } = await renderHome(SEED_COMPANY_INFO);
    const ld = JSON.parse(container.querySelector('script[type="application/ld+json"]')!.textContent!);
    expect(ld['@id']).toBe(`${SITE_URL}/#business`);
    expect(ld.telephone).toBe(SEED_COMPANY_INFO.identity.phone);
    expect(ld.areaServed).toHaveLength(SEED_COMPANY_INFO.service_area.places.length + 1);
  });

  it('hands the service cards, portfolio, and testimonials to their sections', async () => {
    const { container } = await renderHome(SEED_COMPANY_INFO);
    expect(container.querySelector('[data-cards]')).toHaveAttribute(
      'data-cards',
      String(SEED_COMPANY_INFO.home_services.length),
    );
    expect(container.querySelector('[data-portfolio]')).toHaveAttribute('data-portfolio', '1');
    expect(getTestimonials).toHaveBeenCalledTimes(1);
    expect(container.querySelector('[data-testimonials]')).toHaveAttribute('data-testimonials', '1');
  });

  it('keeps a text written with </script> inert in the JSON-LD (the console edits it)', async () => {
    const hostile = 'Lavori </script><script>alert(1)</script> <!-- fine';
    const { container } = await renderHome({
      ...SEED_COMPANY_INFO,
      services: { ...SEED_COMPANY_INFO.services, summary: hostile },
    });

    expect(container.querySelectorAll('script')).toHaveLength(1);
    const script = container.querySelector('script[type="application/ld+json"]')!;
    expect(script.textContent).not.toMatch(/<\/script|<!--/i);
    expect(JSON.parse(script.textContent!).description).toBe(hostile);
  });
});
