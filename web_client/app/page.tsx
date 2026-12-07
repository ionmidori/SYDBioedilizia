import { Suspense } from 'react';
import type { Metadata } from 'next';
import { Navbar } from '@/components/sections/Navbar';
import { Hero } from '@/components/sections/Hero';
import { CantiereStories } from '@/components/home/CantiereStories';
import { ScrollSequenceCanvas } from '@/components/home/ScrollSequenceCanvas';
import { Services } from '@/components/sections/Services';
import { WhatWeDo } from '@/components/sections/WhatWeDo';
import { Portfolio } from '@/components/sections/Portfolio';
import { Testimonials } from '@/components/sections/Testimonials';
import { Footer } from '@/components/sections/Footer';
import ChatWidget from '@/components/chat/ChatWidget';
import { serializeJsonLd } from '@/lib/blog/seo';
import { getCompanyInfo } from '@/lib/company-info/server';
import { parseSocialLinks } from '@/lib/company-info/social';
import { businessJsonLd } from '@/lib/company-info/structured-data';
import { getPortfolio } from '@/lib/portfolio/server';
import { portfolioShareImage } from '@/lib/portfolio/structured-data';
import { getTestimonials } from '@/lib/testimonials/server';
import { shareMetadata } from '@/lib/site-share';

/** Link preview with a real project photo (same cached fetch as the page). */
export async function generateMetadata(): Promise<Metadata> {
  const image = portfolioShareImage(await getPortfolio());
  return {
    alternates: { canonical: '/' },
    ...(image ? shareMetadata(image) : {}),
  };
}

export default async function Home() {
  const [portfolio, companyInfo, testimonials] = await Promise.all([
    getPortfolio(),
    getCompanyInfo(),
    getTestimonials(),
  ]);

  const jsonLd = businessJsonLd(companyInfo, {
    imageUrl: portfolioShareImage(portfolio)?.url,
  });
  const social = parseSocialLinks(companyInfo.sections);

  return (
    <main className="min-h-screen bg-canvas text-ink overflow-x-clip selection:bg-primary/30">
      <script
        type="application/ld+json"
        // Company texts are edited in the admin console: `<` is escaped so none can close the script.
        dangerouslySetInnerHTML={{ __html: serializeJsonLd(jsonLd) }}
      />
      <Navbar />
      <Hero
        stories={
          <CantiereStories
            instagram={social.instagram}
            projects={portfolio}
            variant="notch"
          />
        }
      />
      <ScrollSequenceCanvas />
      <Services items={companyInfo.home_services} />
      <WhatWeDo />
      <Portfolio initial={portfolio} />
      <Testimonials initial={testimonials} />
      <Footer />
      <Suspense fallback={null}>
        <ChatWidget />
      </Suspense>
    </main>
  );
}
