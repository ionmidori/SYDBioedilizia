export type SequenceVariant = 'mobile' | 'desktop';

export interface SequenceBeatWindow {
  readonly start: number;
  readonly end: number;
}

export interface SequenceVariantSpec {
  readonly frameCount: number;
  readonly width: number;
  readonly height: number;
  readonly basePath: string;
  /** Scroll progress windows in which beat 1 and beat 2 are readable. */
  readonly beatWindows: readonly [SequenceBeatWindow, SequenceBeatWindow];
}

export interface SequenceBeat {
  readonly id: '01' | '02';
  readonly eyebrow: string;
  readonly title: string;
  readonly subtitle: string;
  readonly ctaLabel: string;
  readonly chatPrompt: string;
}

export const SYD_SEQUENCE_MANIFEST: {
  readonly mobile: SequenceVariantSpec;
  readonly desktop: SequenceVariantSpec;
  readonly desktopFallbackUrl: string;
  readonly beats: readonly [SequenceBeat, SequenceBeat];
} = {
  // Both variants fly over Rome and through the window into the sketch (desktop: frames 1-77,
  // mobile: 1-70, already inside from about 40), then the sketch becomes the finished room
  // (mobile: from 71). The beats sit on that second part, except the mobile rendering beat,
  // which opens on the sketch: rendering while the drawing turns real, quote on the finished room.
  mobile: {
    frameCount: 120,
    width: 480,
    height: 854,
    basePath: '/editorial/syd-sequence/mobile',
    beatWindows: [
      { start: 0.42, end: 0.68 },
      { start: 0.74, end: 0.95 },
    ],
  },
  desktop: {
    frameCount: 137,
    width: 1280,
    height: 720,
    basePath: '/editorial/syd-sequence/desktop',
    beatWindows: [
      { start: 0.56, end: 0.76 },
      { start: 0.8, end: 0.97 },
    ],
  },
  desktopFallbackUrl: '/editorial/syd-sequence/desktop-finished.webp',
  beats: [
    {
      id: '01',
      eyebrow: '01 · Rendering 3D',
      title: 'Vedi la tua casa prima del cantiere',
      subtitle:
        'Esplora luci, volumi e materiali sul tuo ambiente reale prima di confermare le lavorazioni.',
      ctaLabel: 'Crea rendering',
      chatPrompt: 'Vorrei creare un rendering 3D fotorealistico del mio appartamento.',
    },
    {
      id: '02',
      eyebrow: '02 · Preventivo',
      title: 'Dalla foto al computo trasparente',
      subtitle:
        'Carica gli scatti del tuo appartamento e ottieni una bozza strutturata voce per voce, pronta per la verifica tecnica.',
      ctaLabel: 'Avvia bozza',
      chatPrompt: 'Vorrei avviare una bozza di preventivo a partire dalle foto di casa.',
    },
  ],
};

export function getSequenceFrameUrl(variant: SequenceVariant, index: number): string {
  const spec = SYD_SEQUENCE_MANIFEST[variant];
  const clamped = Math.max(0, Math.min(spec.frameCount - 1, Math.round(index)));
  const padded = String(clamped + 1).padStart(3, '0');
  return `${spec.basePath}/frame-${padded}.webp`;
}

export function getActiveSequenceBeat(variant: SequenceVariant, progress: number): 0 | 1 | null {
  const [beatOne, beatTwo] = SYD_SEQUENCE_MANIFEST[variant].beatWindows;
  if (progress >= beatOne.start && progress <= beatOne.end) return 0;
  if (progress >= beatTwo.start && progress <= beatTwo.end) return 1;
  return null;
}

export const HERO_MINIMAL_MEDIA = {
  desktopUrl: '/editorial/hero-minimal-desktop.webp',
  mobileUrl: '/editorial/hero-minimal-mobile.webp',
  desktopWidth: 1600,
  desktopHeight: 892,
  mobileWidth: 1080,
  mobileHeight: 1342,
  alt: 'Salone minimal romano con pareti in calce antica, divano in bouclé caldo, ulivo in vaso di terracotta e luce radente che sfuma in linee e quote architettoniche a matita su carta alabastro',
} as const;

export const SERVICES_DETAIL_MEDIA = {
  src: '/editorial/services-detail.webp',
  width: 960,
  height: 1287,
  alt: 'Dettaglio architettonico di luce radente su intonaco a calce alabastro, nicchia in travertino romano con profilo in rovere naturale e anfora scultorea in terracotta',
} as const;

export const MATERIAL_BRIDGE_MEDIA = {
  desktopUrl: '/editorial/bio-bridge-desktop.webp',
  mobileUrl: '/editorial/bio-bridge-mobile.webp',
  desktopWidth: 1600,
  desktopHeight: 900,
  mobileWidth: 960,
  mobileHeight: 1200,
  alt: 'Incontro tra lastre di travertino romano, intonaco alabastro e falegnameria in rovere naturale in luce pomeridiana',
  words: ['Materia', 'Struttura', 'Luce'],
  caption: 'Materia · Struttura · Luce',
} as const;

export const TESTIMONIALS_DETAIL_MEDIA = {
  src: '/editorial/testimonials-detail.webp',
  width: 1600,
  height: 900,
  alt: 'Zona giorno romana completata con pavimento in travertino levigato, boiserie in rovere naturale e luce calda al tramonto',
} as const;
