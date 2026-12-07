import type { Block, Section } from '@/types/company-info';

export type SocialPlatform = 'instagram' | 'tiktok';

export interface SocialLink {
  platform: SocialPlatform;
  handle: string;
  url: string;
}

export interface CompanySocial {
  instagram: SocialLink | null;
  tiktok: SocialLink | null;
}

export const EMPTY_COMPANY_SOCIAL: CompanySocial = {
  instagram: null,
  tiktok: null,
};

// Only separators/markdown before the @: never another platform's handle or an email domain.
// A full profile link is accepted too, as in the JSON-LD (`extractSocialUrls`).
const INSTAGRAM_PATTERN =
  /\binstagram\b[\s:*_–—-]*@([a-zA-Z0-9._]+)|https:\/\/(?:www\.)?instagram\.com\/(?!(?:p|reel|reels|explore|stories)\/)([a-zA-Z0-9._]+)/i;
const TIKTOK_PATTERN =
  /\btiktok\b[\s:*_–—-]*@([a-zA-Z0-9._]+)|https:\/\/(?:www\.)?tiktok\.com\/@([a-zA-Z0-9._]+)/i;

function extractLines(blocks: readonly Block[]): string[] {
  const lines: string[] = [];
  for (const block of blocks) {
    switch (block.type) {
      case 'ul':
      case 'ol':
        lines.push(...block.items);
        break;
      case 'definitions':
        for (const item of block.items) {
          lines.push(`${item.term} ${item.description}`);
        }
        break;
      case 'lead':
      case 'p':
      case 'note':
      case 'callout':
        lines.push(block.text);
        break;
    }
  }
  return lines;
}

function cleanHandle(raw: string): string {
  return raw.replace(/[.,;:!?]+$/, '');
}

/**
 * Extracts verified Instagram and TikTok links from the builtin `social` section
 * of CompanyInfo so UI components never hardcode social handles.
 */
export function parseSocialLinks(sections: readonly Section[]): CompanySocial {
  const socialSection = sections.find((section) => section.slug === 'social');
  if (!socialSection || socialSection.blocks.length === 0) {
    return EMPTY_COMPANY_SOCIAL;
  }

  let instagram: SocialLink | null = null;
  let tiktok: SocialLink | null = null;

  for (const line of extractLines(socialSection.blocks)) {
    if (!instagram) {
      const match = INSTAGRAM_PATTERN.exec(line);
      const username = match ? cleanHandle(match[1] ?? match[2]) : '';
      if (username) {
        instagram = {
          platform: 'instagram',
          handle: `@${username}`,
          url: `https://www.instagram.com/${username}/`,
        };
      }
    }

    if (!tiktok) {
      const match = TIKTOK_PATTERN.exec(line);
      const username = match ? cleanHandle(match[1] ?? match[2]) : '';
      if (username) {
        tiktok = {
          platform: 'tiktok',
          handle: `@${username}`,
          url: `https://www.tiktok.com/@${username}`,
        };
      }
    }

    if (instagram && tiktok) break;
  }

  return { instagram, tiktok };
}
