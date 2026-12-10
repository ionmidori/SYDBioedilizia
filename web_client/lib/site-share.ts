/**
 * Link-preview metadata (OpenGraph / Twitter) shared by the root layout and the
 * homepage. The default image is the brand logo — never a stock photo, which a
 * preview would present as our work. The homepage replaces it with the photo of
 * its first real portfolio project (`portfolioShareImage`).
 */
import type { Metadata } from 'next';
import { BRAND_NAME, DEFAULT_OG_IMAGE } from '@/lib/brand';
import { SITE_URL } from '@/lib/site';

/**
 * Home title, used as the page <title> (app/layout.tsx) and in link previews: one
 * text, at most 60 characters so Google does not truncate it.
 */
export const SITE_TITLE = 'SYD BIOEDILIZIA - Ristrutturazioni e Bioedilizia a Roma';
const DESCRIPTION = 'Eccellenza nelle ristrutturazioni tradizionali e bioedilizia a Roma e provincia.';

export interface ShareImage {
    url: string;
    alt: string;
    width?: number;
    height?: number;
}

export const DEFAULT_SHARE_IMAGE: ShareImage = {
    url: DEFAULT_OG_IMAGE.url,
    alt: BRAND_NAME,
    width: DEFAULT_OG_IMAGE.width,
    height: DEFAULT_OG_IMAGE.height,
};

/** Per-page text of the preview; `path` is appended to the site URL (e.g. '/faq'). */
export interface SharePage {
    title?: string;
    description?: string;
    path?: string;
}

/**
 * A page that sets its own `openGraph` replaces the layout's whole object (Next
 * does not merge it), so it would lose the image: pages build theirs here.
 */
export function shareMetadata(
    image: ShareImage = DEFAULT_SHARE_IMAGE,
    page: SharePage = {}
): Pick<Metadata, 'openGraph' | 'twitter'> {
    const title = page.title ?? SITE_TITLE;
    const description = page.description ?? DESCRIPTION;
    return {
        openGraph: {
            title,
            description,
            url: `${SITE_URL}${page.path ?? ''}`,
            siteName: 'SYD BIOEDILIZIA',
            locale: 'it_IT',
            type: 'website',
            images: [image],
        },
        twitter: {
            card: 'summary_large_image',
            title,
            description,
            images: [image.url],
        },
    };
}
