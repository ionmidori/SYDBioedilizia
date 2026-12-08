export type SequenceVariant = 'mobile' | 'desktop';

export interface SequenceBeatWindow {
  readonly start: number;
  readonly end: number;
}

export interface SequenceVariantSpec {
  readonly frameCount: number;
  /** Last frame of the drone flight and the scroll progress that reaches it. */
  readonly flightEnd: { readonly frame: number; readonly progress: number };
  readonly width: number;
  readonly height: number;
  readonly basePath: string;
  /** Scroll progress windows in which each beat is readable, in the order of `beats`. */
  readonly beatWindows: readonly SequenceBeatWindow[];
}

export interface SequenceBeat {
  readonly id: '01' | '02' | '03' | '04';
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
  readonly beats: readonly SequenceBeat[];
} = {
  // Both variants fly over Rome and through the window into the sketch (desktop: frames 1-153,
  // mobile: 1-95, already inside from about 55), then the sketch becomes the finished room.
  // The flight has more frames per scrolled pixel, because there the picture changes most.
  // Beats: the company on the opening view, design advice during the approach, the quote from
  // the first frame fully inside the sketch (desktop: 119, mobile: 54), the rendering while the
  // sketch turns into the finished room.
  mobile: {
    frameCount: 145,
    flightEnd: { frame: 94, progress: 0.58 },
    width: 480,
    height: 854,
    basePath: '/editorial/syd-sequence/mobile',
    beatWindows: [
      { start: 0, end: 0.11 },
      { start: 0.15, end: 0.28 },
      { start: 0.33, end: 0.6 },
      { start: 0.68, end: 0.95 },
    ],
  },
  desktop: {
    frameCount: 246,
    flightEnd: { frame: 152, progress: 0.56 },
    width: 1280,
    height: 720,
    basePath: '/editorial/syd-sequence/desktop',
    beatWindows: [
      { start: 0, end: 0.12 },
      { start: 0.17, end: 0.34 },
      { start: 0.435, end: 0.66 },
      { start: 0.72, end: 0.97 },
    ],
  },
  desktopFallbackUrl: '/editorial/syd-sequence/desktop-finished.webp',
  beats: [
    {
      id: '01',
      eyebrow: '01 · Assistente SYD',
      title: 'Conosci SYD, chiedi in chat',
      subtitle:
        'Lavori svolti, zone servite, garanzie: l’assistente SYD ti dà le informazioni che cerchi sulla società.',
      ctaLabel: 'Chiedi a SYD',
      chatPrompt: 'Vorrei informazioni sulla società SYD Bioedilizia.',
    },
    {
      id: '02',
      eyebrow: '02 · Consigli di design',
      title: 'Idee su misura per la tua casa',
      subtitle:
        'Stili, colori, materiali e spazi: racconta a SYD cosa ti piace e ricevi consigli per i tuoi ambienti.',
      ctaLabel: 'Chiedi un consiglio',
      chatPrompt: 'Vorrei qualche consiglio di design per la mia casa.',
    },
    {
      id: '03',
      eyebrow: '03 · Preventivo',
      title: 'Dalla foto al computo trasparente',
      subtitle:
        'Carica gli scatti del tuo appartamento e ottieni una bozza strutturata voce per voce, pronta per la verifica tecnica.',
      ctaLabel: 'Avvia bozza',
      chatPrompt: 'Vorrei avviare una bozza di preventivo a partire dalle foto di casa.',
    },
    {
      id: '04',
      eyebrow: '04 · Rendering 3D',
      title: 'Vedi la tua casa prima del cantiere',
      subtitle:
        'Esplora luci, volumi e materiali sul tuo ambiente reale prima di confermare le lavorazioni.',
      ctaLabel: 'Crea rendering',
      chatPrompt: 'Vorrei creare un rendering 3D fotorealistico del mio appartamento.',
    },
  ],
};

/**
 * Screens that get the landscape (`desktop`) frames: large ones and phones held sideways.
 * Not `orientation: landscape`: an open on-screen keyboard makes a portrait phone match it.
 */
export const SEQUENCE_DESKTOP_MEDIA = '(min-width: 1024px), (min-aspect-ratio: 3/2)';

export function getSequenceFrameUrl(variant: SequenceVariant, index: number): string {
  const spec = SYD_SEQUENCE_MANIFEST[variant];
  const clamped = Math.max(0, Math.min(spec.frameCount - 1, Math.round(index)));
  const padded = String(clamped + 1).padStart(3, '0');
  return `${spec.basePath}/frame-${padded}.webp`;
}

/** Whole frame to show at a scroll progress: linear in the flight, then linear in the room. */
export function getSequenceFrameIndex(variant: SequenceVariant, progress: number): number {
  const { frameCount, flightEnd } = SYD_SEQUENCE_MANIFEST[variant];
  const clamped = Math.max(0, Math.min(1, progress));
  if (clamped <= flightEnd.progress) {
    return Math.round((clamped / flightEnd.progress) * flightEnd.frame);
  }
  const roomProgress = (clamped - flightEnd.progress) / (1 - flightEnd.progress);
  return Math.round(flightEnd.frame + roomProgress * (frameCount - 1 - flightEnd.frame));
}

/** Index of the beat to show at a scroll progress, or null while the picture is alone. */
export function getActiveSequenceBeat(variant: SequenceVariant, progress: number): number | null {
  const index = SYD_SEQUENCE_MANIFEST[variant].beatWindows.findIndex(
    ({ start, end }) => progress >= start && progress <= end,
  );
  return index === -1 ? null : index;
}

export const HERO_MINIMAL_MEDIA = {
  desktopUrl: '/editorial/hero-minimal-desktop.webp',
  mobileUrl: '/editorial/hero-minimal-mobile-tall.webp',
  desktopWidth: 1600,
  desktopHeight: 892,
  mobileWidth: 1080,
  mobileHeight: 1935,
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
