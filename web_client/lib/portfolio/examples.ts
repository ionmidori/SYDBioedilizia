/**
 * Example reference plates (local curated architectural interiors): the gallery
 * adds them AFTER the real projects until it has `PORTFOLIO_MIN_CARDS` cards,
 * so it never looks empty while the portfolio is growing. They are not work of
 * the company, so they are always shown with an "Esempio" label, carry no
 * place, size, duration or budget, and never reach structured data (JSON-LD).
 * Each real project published from the Console pushes one of them out.
 */
import type { PortfolioItem } from './types';

const NO_STATS = { area: '', duration: '', budget: '' };

export const exampleProjects: PortfolioItem[] = [
    {
        id: 'example-1',
        title: 'Soggiorno moderno',
        category: 'Soggiorno',
        location: '',
        image: '/editorial/examples/example-01.webp',
        description: 'Intonaci caldi, rovere naturale e luce radente per un soggiorno essenziale.',
        stats: NO_STATS,
    },
    {
        id: 'example-2',
        title: 'Cucina minimal',
        category: 'Cucina',
        location: '',
        image: '/editorial/examples/example-02.webp',
        description: 'Isola monolitica, volumi puliti e dettagli in legno naturale a vista.',
        stats: NO_STATS,
    },
    {
        id: 'example-3',
        title: 'Bagno spa',
        category: 'Bagno',
        location: '',
        image: '/editorial/examples/example-03.webp',
        description: 'Vasca scultorea e pareti materiche in pietra e calce con luce naturale.',
        stats: NO_STATS,
    },
    {
        id: 'example-4',
        title: 'Open space luminoso',
        category: 'Intero Appartamento',
        location: '',
        image: '/editorial/examples/example-04.webp',
        description: 'Distribuzione fluida tra zona giorno e cucina con grandi vetrate e pietra.',
        stats: NO_STATS,
    },
    {
        id: 'example-5',
        title: 'Camera zen',
        category: 'Camera da letto',
        location: '',
        image: '/editorial/examples/example-05.webp',
        description: 'Toni calce, lino naturale e legno massello per una zona notte silenziosa.',
        stats: NO_STATS,
    },
    {
        id: 'example-6',
        title: 'Studio domestico',
        category: 'Ufficio',
        location: '',
        image: '/editorial/examples/example-06.webp',
        description: 'Partizioni vetrate in legno naturale per uno spazio di lavoro luminoso e raccolto.',
        stats: NO_STATS,
    },
];
