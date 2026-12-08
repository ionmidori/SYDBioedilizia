import fs from 'fs';
import path from 'path';
import {
  HERO_MINIMAL_MEDIA,
  MATERIAL_BRIDGE_MEDIA,
  SERVICES_DETAIL_MEDIA,
  SYD_SEQUENCE_MANIFEST,
  TESTIMONIALS_DETAIL_MEDIA,
  getActiveSequenceBeat,
  getSequenceFrameIndex,
  getSequenceFrameUrl,
} from '../home-media';

describe('home-media manifest', () => {
  it('returns padded desktop and mobile sequence frame URLs with clamping', () => {
    expect(getSequenceFrameUrl('desktop', 0)).toBe('/editorial/syd-sequence/desktop/frame-001.webp');
    expect(getSequenceFrameUrl('desktop', 245)).toBe('/editorial/syd-sequence/desktop/frame-246.webp');
    expect(getSequenceFrameUrl('desktop', -5)).toBe('/editorial/syd-sequence/desktop/frame-001.webp');
    expect(getSequenceFrameUrl('desktop', 999)).toBe('/editorial/syd-sequence/desktop/frame-246.webp');

    expect(getSequenceFrameUrl('mobile', 0)).toBe('/editorial/syd-sequence/mobile/frame-001.webp');
    expect(getSequenceFrameUrl('mobile', 144)).toBe('/editorial/syd-sequence/mobile/frame-145.webp');
    expect(getSequenceFrameUrl('mobile', -3)).toBe('/editorial/syd-sequence/mobile/frame-001.webp');
    expect(getSequenceFrameUrl('mobile', 500)).toBe('/editorial/syd-sequence/mobile/frame-145.webp');
  });

  it.each(['mobile', 'desktop'] as const)('shows one %s beat at a time, in order', (variant) => {
    const { beatWindows } = SYD_SEQUENCE_MANIFEST[variant];
    expect(beatWindows).toHaveLength(SYD_SEQUENCE_MANIFEST.beats.length);
    beatWindows.forEach(({ start, end }, index) => {
      expect(getActiveSequenceBeat(variant, start)).toBe(index);
      expect(getActiveSequenceBeat(variant, end)).toBe(index);
      // The picture stays alone before the next beat and at the very end
      expect(getActiveSequenceBeat(variant, end + 0.01)).toBeNull();
    });
    expect(getActiveSequenceBeat(variant, 0)).toBe(0);
    expect(getActiveSequenceBeat(variant, 1)).toBeNull();
  });

  it.each([
    ['mobile', 53],
    ['desktop', 118],
  ] as const)('opens the %s quote on the first frame inside the sketched room', (variant, frame) => {
    const quote = SYD_SEQUENCE_MANIFEST[variant].beatWindows[2];
    expect(getSequenceFrameIndex(variant, quote.start)).toBe(frame);
  });

  it.each(['mobile', 'desktop'] as const)('maps %s progress to whole frames from first to last', (variant) => {
    const { frameCount, flightEnd } = SYD_SEQUENCE_MANIFEST[variant];
    expect(getSequenceFrameIndex(variant, -0.1)).toBe(0);
    expect(getSequenceFrameIndex(variant, 0)).toBe(0);
    expect(getSequenceFrameIndex(variant, flightEnd.progress)).toBe(flightEnd.frame);
    expect(getSequenceFrameIndex(variant, 1)).toBe(frameCount - 1);
    expect(getSequenceFrameIndex(variant, 1.1)).toBe(frameCount - 1);
    expect(Number.isInteger(getSequenceFrameIndex(variant, 0.3333))).toBe(true);
  });

  it('presents the company, design advice, the quote and the rendering in this order', () => {
    expect(SYD_SEQUENCE_MANIFEST.beats.map((beat) => beat.eyebrow)).toEqual([
      '01 · Assistente SYD',
      '02 · Consigli di design',
      '03 · Preventivo',
      '04 · Rendering 3D',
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

    expect(SYD_SEQUENCE_MANIFEST.beats.map((beat) => beat.id)).toEqual(['01', '02', '03', '04']);
    expect(MATERIAL_BRIDGE_MEDIA.caption).toBe('Materia · Struttura · Luce');
    expect(MATERIAL_BRIDGE_MEDIA.words).toEqual(['Materia', 'Struttura', 'Luce']);
  });
});
