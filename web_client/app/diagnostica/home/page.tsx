import type { Metadata } from 'next';
import { HomeTestStart } from '@/components/diagnostics/HomeVariantRunner';

/** Start of the automatic home test (lib/diagnostics/home-variants.ts). Not linked. Temporary. */
export const metadata: Metadata = {
    title: 'Prova della home',
    robots: { index: false, follow: false, nocache: true },
};

export default function HomeTestPage() {
    return (
        <main className="mx-auto max-w-xl px-4 py-10">
            <h1 className="font-serif text-2xl text-ink">Prova della home</h1>
            <p className="mt-2 text-sm text-ink-muted">
                La prova dura fino a quattro minuti. La pagina si ricarica da sola più volte: lasciala aperta e in primo
                piano, senza toccarla, finché non compare il messaggio finale con il codice.
            </p>
            <HomeTestStart />
        </main>
    );
}
