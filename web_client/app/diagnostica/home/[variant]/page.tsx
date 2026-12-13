import { Suspense } from 'react';
import type { Metadata } from 'next';
import { notFound } from 'next/navigation';
import ChatWidget from '@/components/chat/ChatWidget';
import { HomeVariantRunner } from '@/components/diagnostics/HomeVariantRunner';
import { CantiereStories } from '@/components/home/CantiereStories';
import { ScrollSequenceCanvas } from '@/components/home/ScrollSequenceCanvas';
import { Footer } from '@/components/sections/Footer';
import { Hero } from '@/components/sections/Hero';
import { Navbar } from '@/components/sections/Navbar';
import { Portfolio } from '@/components/sections/Portfolio';
import { Services } from '@/components/sections/Services';
import { Testimonials } from '@/components/sections/Testimonials';
import { WhatWeDo } from '@/components/sections/WhatWeDo';
import { getCompanyInfo } from '@/lib/company-info/server';
import { parseSocialLinks } from '@/lib/company-info/social';
import { EARLY_PROBE_SCRIPT } from '@/lib/diagnostics/home-variant-probe';
import { HOME_VARIANTS } from '@/lib/diagnostics/home-variants';
import { getPortfolio } from '@/lib/portfolio/server';
import { getTestimonials } from '@/lib/testimonials/server';

/**
 * The home (app/page.tsx) with only the parts of one variant, plus the probe.
 * Keep the order of the sections the same as the home. Not linked. Temporary.
 */
export const metadata: Metadata = {
    title: 'Prova della home',
    robots: { index: false, follow: false, nocache: true },
};

export const dynamicParams = false;

export function generateStaticParams(): { variant: string }[] {
    return HOME_VARIANTS.map(({ id }) => ({ variant: id }));
}

export default async function HomeVariantPage({ params }: { params: Promise<{ variant: string }> }) {
    const { variant: id } = await params;
    const variant = HOME_VARIANTS.find((v) => v.id === id);
    if (!variant) notFound();

    const [portfolio, companyInfo, testimonials] = await Promise.all([
        getPortfolio(),
        getCompanyInfo(),
        getTestimonials(),
    ]);
    const social = parseSocialLinks(companyInfo.sections);
    const has = (part: (typeof variant.parts)[number]) => variant.parts.includes(part);

    return (
        <main className="min-h-screen bg-canvas text-ink overflow-x-clip selection:bg-primary/30">
            <script dangerouslySetInnerHTML={{ __html: EARLY_PROBE_SCRIPT }} />
            {has('hero') && (
                <>
                    <Navbar />
                    <Hero
                        stories={<CantiereStories instagram={social.instagram} projects={portfolio} variant="notch" />}
                    />
                </>
            )}
            {/* The hero keeps the sequence below the fold, so its frames do not load: same here. */}
            {has('sequence') && !has('hero') && <div className="h-svh" aria-hidden="true" />}
            {has('sequence') && <ScrollSequenceCanvas />}
            {has('sections') && (
                <>
                    <Services items={companyInfo.home_services} />
                    <WhatWeDo />
                    <Portfolio initial={portfolio} />
                    <Testimonials initial={testimonials} />
                    <Footer />
                </>
            )}
            {has('chat') && (
                <Suspense fallback={null}>
                    <ChatWidget />
                </Suspense>
            )}
            <HomeVariantRunner variant={variant.id} />
        </main>
    );
}
