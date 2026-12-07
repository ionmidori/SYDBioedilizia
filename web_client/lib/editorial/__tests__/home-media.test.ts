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
    expect(getSequenceFrameUrl('desktop', 59)).toBe('/editorial/syd-sequence/desktop/frame-060.webp');
    expect(getSequenceFrameUrl('desktop', -5)).toBe('/editorial/syd-sequence/desktop/frame-001.webp');
    expect(getSequenceFrameUrl('desktop', 999)).toBe('/editorial/syd-sequence/desktop/frame-060.webp');

    expect(getSequenceFrameUrl('mobile', 0)).toBe('/editorial/syd-sequence/mobile/frame-001.webp');
    expect(getSequenceFrameUrl('mobile', 71)).toBe('/editorial/syd-sequence/mobile/frame-072.webp');
    expect(getSequenceFrameUrl('mobile', -3)).toBe('/editorial/syd-sequence/mobile/frame-001.webp');
    expect(getSequenceFrameUrl('mobile', 500)).toBe('/editorial/syd-sequence/mobile/frame-072.webp');
  });

  it('activates sequence beats strictly inside the approved scroll windows', () => {
    // Entry pure video
    expect(getActiveSequenceBeat(0)).toBeNull();
    expect(getActiveSequenceBeat(0.05)).toBeNull();
    expect(getActiveSequenceBeat(0.15)).toBeNull();

    // Beat 1: Preventivo (0.16 - 0.44)
    expect(getActiveSequenceBeat(0.16)).toBe(0);
    expect(getActiveSequenceBeat(0.3)).toBe(0);
    expect(getActiveSequenceBeat(0.44)).toBe(0);

    // Mid-transition pure video
    expect(getActiveSequenceBeat(0.45)).toBeNull();
    expect(getActiveSequenceBeat(0.5)).toBeNull();
    expect(getActiveSequenceBeat(0.55)).toBeNull();

    // Beat 2: Rendering 3D (0.56 - 0.84)
    expect(getActiveSequenceBeat(0.56)).toBe(1);
    expect(getActiveSequenceBeat(0.7)).toBe(1);
    expect(getActiveSequenceBeat(0.84)).toBe(1);

    // Exit pure video
    expect(getActiveSequenceBeat(0.85)).toBeNull();
    expect(getActiveSequenceBeat(0.92)).toBeNull();
    expect(getActiveSequenceBeat(1)).toBeNull();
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
