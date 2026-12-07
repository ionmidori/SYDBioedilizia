import type { Section } from '@/types/company-info';
import { EMPTY_COMPANY_SOCIAL, parseSocialLinks } from '../social';

describe('parseSocialLinks', () => {
  it('returns empty social links when no social section exists', () => {
    const sections: Section[] = [
      {
        slug: 'chi-siamo',
        title: 'Chi siamo',
        order: 1,
        blocks: [{ type: 'p', text: 'Impresa edile a Roma.' }],
      },
    ];

    expect(parseSocialLinks(sections)).toEqual(EMPTY_COMPANY_SOCIAL);
  });

  it('extracts Instagram and TikTok handles and canonical URLs from the social section', () => {
    const sections: Section[] = [
      {
        slug: 'social',
        title: 'Social',
        order: 5,
        blocks: [
          {
            type: 'ul',
            items: [
              'Instagram: @syd_bioedilizia_roma.',
              'TikTok: @syd.cantieri!',
            ],
          },
        ],
      },
    ];

    expect(parseSocialLinks(sections)).toEqual({
      instagram: {
        platform: 'instagram',
        handle: '@syd_bioedilizia_roma',
        url: 'https://www.instagram.com/syd_bioedilizia_roma/',
      },
      tiktok: {
        platform: 'tiktok',
        handle: '@syd.cantieri',
        url: 'https://www.tiktok.com/@syd.cantieri',
      },
    });
  });

  it.each([
    ['**Instagram:** @syd_bioedilizia', '@syd_bioedilizia'],
    ['Instagram: https://www.instagram.com/syd_bioedilizia/', '@syd_bioedilizia'],
    ['Guarda https://www.instagram.com/reel/abc123/', undefined],
    ['Instagram: in arrivo, TikTok: @syd.bioedilizia', undefined],
    ['Instagram: scrivici a info@example.it', undefined],
  ])('reads only the handle that follows the platform name: %s', (line, handle) => {
    const sections: Section[] = [
      { slug: 'social', title: 'Social', order: 5, blocks: [{ type: 'ul', items: [line] }] },
    ];
    expect(parseSocialLinks(sections).instagram?.handle).toBe(handle);
  });

  it('supports definition list blocks and ignores sections with empty blocks', () => {
    const sections: Section[] = [
      {
        slug: 'social',
        title: 'Social',
        order: 5,
        blocks: [
          {
            type: 'definitions',
            items: [{ term: 'Instagram', description: '@syd_architettura' }],
          },
        ],
      },
    ];

    expect(parseSocialLinks(sections)).toEqual({
      instagram: {
        platform: 'instagram',
        handle: '@syd_architettura',
        url: 'https://www.instagram.com/syd_architettura/',
      },
      tiktok: null,
    });
  });
});
