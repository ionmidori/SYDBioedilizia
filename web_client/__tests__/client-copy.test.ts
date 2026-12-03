/**
 * The words the client reads about the quote (decision of 2 Dec 2026): the request goes to
 * «SYD Bioedilizia», never to a team, a technician, a review or an automatic system;
 * "revisione" as a version of the quote is «versione». The draft itself stays declared
 * «generata automaticamente» (transparency on the AI, decision of 3 Dec 2026). Same rule as the backend guard
 * (`backend_python/tests/unit/test_client_copy.py`). The admin console (`/admin`) keeps its words.
 *
 * Read: the quote journey of the client (card, send dialog, house dashboard, quotes page, the
 * status labels, the company strip of the FAQ). Comments and `data-testid` values are not text.
 */
import { readFileSync } from 'fs';
import path from 'path';

const ROOT = path.resolve(__dirname, '..');
const CLIENT_FILES = [
    'components/confirmations/ConfirmationCard.tsx',
    'components/dashboard/SubmitQuoteDialog.tsx',
    'components/house/HouseQuotePanel.tsx',
    'components/house/OverviewQuoteCard.tsx',
    'components/house/PrecisionGauge.tsx',
    'components/quotes/QuoteListClient.tsx',
    'components/faq/CompanyContextStrip.tsx',
    'lib/house-readiness.ts',
];

const FORBIDDEN =
    /\bteam\b|\btecnico\b|\brevision[ei]\b|\brevisionat\w*|\besamin\w*|sistema automatico|\brev\./gi;

/** The source without comments and test ids: what can reach the screen. */
function visibleSource(file: string): string {
    return readFileSync(path.join(ROOT, file), 'utf8')
        .replace(/\{\/\*[\s\S]*?\*\/\}/g, '')
        .replace(/\/\*[\s\S]*?\*\//g, '')
        .replace(/(^|[^:'"`])\/\/.*$/gm, '$1')
        .replace(/data-testid="[^"]*"/g, '');
}

describe('client copy about the quote', () => {
    it.each(CLIENT_FILES)('%s names no team, technician or review', (file) => {
        const hits = visibleSource(file)
            .split('\n')
            .flatMap((line) => (line.match(FORBIDDEN) ? [`${line.trim().slice(0, 140)}`] : []));
        expect(hits).toEqual([]);
    });

    it('the send button names the request, as the backend reply does', () => {
        const backend = readFileSync(path.join(ROOT, '..', 'backend_python', 'src', 'services', 'quote_step.py'), 'utf8');
        expect(backend).toContain('SEND_BUTTON = "Invia richiesta"');
        expect(visibleSource('components/confirmations/ConfirmationCard.tsx')).toMatch(/>\s*Invia richiesta\s*</);
    });
});
