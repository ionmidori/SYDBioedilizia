import fs from 'fs';
import path from 'path';
import {
  HERO_MINIMAL_MEDIA,
  MATERIAL_BRIDGE_MEDIA,
  SERVICES_DETAIL_MEDIA,
  SYD_SEQUENCE_MANIFEST,
  TESTIMONIALS_DETAIL_MEDIA,
  getActiveSequenceBeat,
  getSequenceFrameUrl,
} from '../home-media';

describe('home-media manifest', () => {
  it('returns padded desktop and mobile sequence frame URLs with clamping', () => {
    expect(getSequenceFrameUrl('desktop', 0)).toBe('/editorial/syd-sequence/desktop/frame-001.webp');
    expect(getSequenceFrameUrl('desktop', 136)).toBe('/editorial/syd-sequence/desktop/frame-137.webp');
    expect(getSequenceFrameUrl('desktop', -5)).toBe('/editorial/syd-sequence/desktop/frame-001.webp');
    expect(getSequenceFrameUrl('desktop', 999)).toBe('/editorial/syd-sequence/desktop/frame-137.webp');

    expect(getSequenceFrameUrl('mobile', 0)).toBe('/editorial/syd-sequence/mobile/frame-001.webp');
    expect(getSequenceFrameUrl('mobile', 119)).toBe('/editorial/syd-sequence/mobile/frame-120.webp');
    expect(getSequenceFrameUrl('mobile', -3)).toBe('/editorial/syd-sequence/mobile/frame-001.webp');
    expect(getSequenceFrameUrl('mobile', 500)).toBe('/editorial/syd-sequence/mobile/frame-120.webp');
  });

  it.each([
    ['mobile', 0.42, 0.68, 0.74, 0.95],
    ['desktop', 0.56, 0.76, 0.8, 0.97],
  ] as const)(
    'activates %s beats strictly inside their scroll windows',
    (variant, oneStart, oneEnd, twoStart, twoEnd) => {
      expect(getActiveSequenceBeat(variant, 0)).toBeNull();
      expect(getActiveSequenceBeat(variant, oneStart - 0.01)).toBeNull();
      expect(getActiveSequenceBeat(variant, oneStart)).toBe(0);
      expect(getActiveSequenceBeat(variant, oneEnd)).toBe(0);
      expect(getActiveSequenceBeat(variant, (oneEnd + twoStart) / 2)).toBeNull();
      expect(getActiveSequenceBeat(variant, twoStart)).toBe(1);
      expect(getActiveSequenceBeat(variant, twoEnd)).toBe(1);
      expect(getActiveSequenceBeat(variant, 1)).toBeNull();
    },
  );

  it('presents the rendering first and the quote second', () => {
    expect(SYD_SEQUENCE_MANIFEST.beats.map((beat) => beat.eyebrow)).toEqual([
      '01 · Rendering 3D',
      '02 · Preventivo',
    ]);
  });

  it.each(['mobile', 'desktop'] as const)('ships exactly the %s frames it declares', (variant) => {
    const { basePath, frameCount } = SYD_SEQUENCE_MANIFEST[variant];
    const files = fs.readdirSync(path.join(process.cwd(), 'public', basePath));
    expect(files).toHaveLength(frameCount);
    expect(files).toContain(path.basename(getSequenceFrameUrl(variant, frameCount - 1)));
  });

  it('references curated /editorial/*.webp plates and never references .glb assets', () => {
    const allUrls = [
      HERO_MINIMAL_MEDIA.desktopUrl,
      HERO_MINIMAL_MEDIA.mobileUrl,
      SERVICES_DETAIL_MEDIA.src,
      MATERIAL_BRIDGE_MEDIA.desktopUrl,
      MATERIAL_BRIDGE_MEDIA.mobileUrl,
      TESTIMONIALS_DETAIL_MEDIA.src,
      SYD_SEQUENCE_MANIFEST.desktopFallbackUrl,
    ];

    for (const url of allUrls) {
      expect(url).toMatch(/^\/editorial\/.+\.webp$/);
      expect(url).not.toMatch(/\.glb$/i);
    }

    expect(SYD_SEQUENCE_MANIFEST.beats).toHaveLength(2);
    expect(SYD_SEQUENCE_MANIFEST.beats[0].id).toBe('01');
    expect(SYD_SEQUENCE_MANIFEST.beats[1].id).toBe('02');
    expect(MATERIAL_BRIDGE_MEDIA.caption).toBe('Materia · Struttura · Luce');
    expect(MATERIAL_BRIDGE_MEDIA.words).toEqual(['Materia', 'Struttura', 'Luce']);
  });
});
