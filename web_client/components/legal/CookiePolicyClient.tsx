"use client";

import React from 'react';
import Link from 'next/link';
import { motion, useReducedMotion } from 'framer-motion';
import { ArrowLeft, Cookie } from 'lucide-react';
import { useCompanyIdentity } from '@/components/providers/CompanyIdentityProvider';
import { legalLine } from '@/lib/company-info/format';
import { PASSKEY_DEVICE_COOKIE } from '@/lib/auth/passkey-device';
import { BROWSER_AFFINITY_COOKIE } from '@/app/api/chat/affinity-cookie';
import { M3Duration, M3EasingFM } from '@/lib/m3-motion';

export function CookiePolicyClient() {
    const reduceMotion = useReducedMotion();
    const identity = useCompanyIdentity();
    return (
        <div className="min-h-screen bg-canvas text-ink selection:bg-accent/30 selection:text-accent-ink">
            {/* Background Atmosphere */}
            <div className="fixed inset-0 overflow-hidden pointer-events-none">
                <div className="absolute top-0 right-0 w-[500px] h-[500px] ambient-glow ambient-glow-teal [--glow-alpha:5%] [--glow-blur:60px] md:[--glow-blur:120px]" />
                <div className="absolute bottom-0 left-0 w-[500px] h-[500px] ambient-glow ambient-glow-gold [--glow-blur:60px] md:[--glow-blur:120px]" />
            </div>

            {/* Navigation */}
            <nav className="sticky top-0 z-50 glass border-b border-line px-6 py-4">
                <div className="max-w-4xl mx-auto flex items-center justify-between">
                    <Link href="/" className="flex items-center gap-2 text-accent-ink hover:text-ink transition-colors group">
                        <ArrowLeft className="w-4 h-4 group-hover:-translate-x-1 transition-transform" />
                        <span className="text-xs font-bold uppercase tracking-widest">Torna alla Home</span>
                    </Link>
                    <div className="flex items-center gap-2">
                        <Cookie className="w-5 h-5 text-accent-ink" />
                        <span className="text-sm font-serif italic text-ink-muted">Syd Bioedilizia - Cookie Policy</span>
                    </div>
                </div>
            </nav>

            <main className="max-w-4xl mx-auto px-6 py-20 relative z-10">
                <motion.div
                    initial={reduceMotion ? false : { opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: M3Duration.medium1, ease: M3EasingFM.decelerate }}
                    className="space-y-12"
                >
                    {/* Header */}
                    <header className="border-b border-line pb-12">
                        <h1 className="text-5xl md:text-7xl font-bold font-serif tracking-tight leading-tight">
                            Cookie <span className="text-primary-ink italic">Policy</span>
                        </h1>
                        <p className="mt-6 text-ink-subtle font-medium tracking-[0.2em] uppercase text-xs">
                            Syd Bioedilizia - Gestione Consenso Trasparente
                        </p>
                    </header>

                    {/* Content */}
                    <div className="prose max-w-3xl space-y-10 text-ink leading-relaxed font-normal">
                        <p className="text-lg leading-relaxed">
                            Questo Sito utilizza cookie tecnici (necessari) e, esclusivamente previo tuo consenso esplicito, strumenti di analisi statistica aggregata e cookie di marketing, utili rispettivamente per consentire funzionalità fondamentali, misurare le performance del sito o proporti contenuti in linea con i tuoi interessi.
                        </p>

                        <section className="space-y-6">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Cosa sono i cookie</h2>
                            <p>
                                I cookie sono piccoli file di testo che vengono automaticamente posizionati sul PC del navigatore all&apos;interno del browser. Essi contengono informazioni di base sulla navigazione in Internet e grazie al browser vengono riconosciuti ogni volta che l&apos;utente visita il sito.
                            </p>
                        </section>

                        <section className="space-y-8">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Le nostre Categorie</h2>

                            <div className="grid gap-6">
                                <CookieCategoryItem
                                    title="1. Cookie Tecnici (Necessari)"
                                    desc="Questi cookie non richiedono consenso e vengono installati automaticamente. Permettono al sito di funzionare correttamente (es. mantenimento della sessione, sicurezza e memorizzazione della tua scelta sul consenso)."
                                    required={true}
                                />
                                <CookieCategoryItem
                                    title="2. Cookie Analitici"
                                    desc="Utilizzati per raccogliere informazioni statistiche in forma aggregata sull'uso e sulle prestazioni del Sito (Vercel Analytics e Speed Insights). Vengono attivati solo dopo il tuo consenso esplicito."
                                />
                                <CookieCategoryItem
                                    title="3. Cookie di Marketing e Profilazione"
                                    desc="Utilizzati, previo tuo esplicito consenso, per mostrarti contenuti e comunicazioni pertinenti con i tuoi interessi."
                                />
                            </div>
                        </section>

                        <section className="space-y-6" aria-labelledby="cookie-elenco">
                            <h2 id="cookie-elenco" className="text-2xl font-serif text-accent-ink italic">Cookie tecnici utilizzati</h2>
                            <p>
                                Questi sono i cookie tecnici installati usando il Sito. Quelli di SYD Bioedilizia servono solo al funzionamento del Sito e non vengono usati per profilarti. <code>_GRECAPTCHA</code> invece è un cookie di terza parte, installato da Google.
                            </p>
                            {/* Phones: one card per cookie (a 4-column table would scroll sideways and cut the purpose). From md: the table. */}
                            <ul className="not-prose space-y-3 md:hidden">
                                {TECHNICAL_COOKIES.map((cookie) => (
                                    <li key={cookie.name} className="rounded-2xl border border-line bg-surface p-4 text-sm">
                                        <p className="font-mono text-xs text-ink break-all">{cookie.name}</p>
                                        <dl className="mt-2 space-y-1 text-ink-muted">
                                            <div><dt className="inline font-bold text-ink">Fornitore: </dt><dd className="inline">{cookie.provider}</dd></div>
                                            <div><dt className="inline font-bold text-ink">Finalità: </dt><dd className="inline">{cookie.purpose}</dd></div>
                                            <div><dt className="inline font-bold text-ink">Durata: </dt><dd className="inline">{cookie.duration}</dd></div>
                                        </dl>
                                    </li>
                                ))}
                            </ul>
                            <div className="not-prose hidden overflow-x-auto rounded-2xl border border-line bg-surface md:block">
                                <table className="w-full min-w-[36rem] border-collapse text-left text-sm">
                                    <caption className="sr-only">Cookie tecnici: nome, fornitore, finalità e durata</caption>
                                    <thead>
                                        <tr className="border-b border-line">
                                            <th scope="col" className="px-4 py-3 font-bold text-ink">Nome</th>
                                            <th scope="col" className="px-4 py-3 font-bold text-ink">Fornitore</th>
                                            <th scope="col" className="px-4 py-3 font-bold text-ink">Finalità</th>
                                            <th scope="col" className="px-4 py-3 font-bold text-ink">Durata</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {TECHNICAL_COOKIES.map((cookie) => (
                                            <tr key={cookie.name} className="border-b border-line last:border-b-0 align-top">
                                                <th scope="row" className="px-4 py-3 font-mono text-xs font-normal text-ink break-all">{cookie.name}</th>
                                                <td className="px-4 py-3 text-ink-muted">{cookie.provider}</td>
                                                <td className="px-4 py-3 text-ink-muted">{cookie.purpose}</td>
                                                <td className="px-4 py-3 text-ink-muted">{cookie.duration}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                            <p className="text-sm text-ink-muted">
                                Oltre ai cookie, il Sito usa la memoria del browser (localStorage e sessionStorage) solo per funzioni tecniche: la sessione di accesso all&apos;area riservata (Firebase Authentication di Google), l&apos;identificativo della conversazione in chat quando scrivi senza account, la stanza su cui stavi lavorando, il completamento della guida introduttiva, il ricordo dell&apos;accesso con passkey e alcune informazioni temporanee per completare l&apos;accesso. Non servono a profilarti e puoi cancellarli in qualsiasi momento dalle impostazioni del browser.
                            </p>
                        </section>

                        <section className="space-y-6">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Come gestire le tue preferenze</h2>
                            <p>
                                Puoi gestire, modificare o revocare il tuo consenso in qualsiasi momento tramite il pop-up banner al primo accesso, cliccando su &ldquo;Preferenze Cookie&rdquo; nel footer del sito oppure utilizzando il pulsante qui sotto. Inoltre, puoi gestire i cookie direttamente dalle impostazioni del tuo browser:
                            </p>
                            <div>
                                <button
                                    type="button"
                                    onClick={() => window.dispatchEvent(new Event('open_cookie_settings'))}
                                    className="inline-flex items-center gap-2 min-h-11 px-6 py-2.5 rounded-xl border border-line bg-surface hover:bg-surface-muted text-sm font-bold text-accent-ink transition-colors cursor-pointer"
                                >
                                    Gestisci Preferenze Cookie
                                </button>
                            </div>
                            <ul className="grid grid-cols-1 md:grid-cols-2 gap-4 list-none p-0">
                                <BrowserLink name="Google Chrome" url="https://support.google.com/chrome/answer/95647?hl=it" />
                                <BrowserLink name="Mozilla Firefox" url="https://support.mozilla.org/it/kb/Gestione%20dei%20cookie" />
                                <BrowserLink name="Safari" url="https://support.apple.com/it-it/guide/deployment/depf7d5714d4/web" />
                                <BrowserLink name="Microsoft Edge" url="https://support.microsoft.com/it-it/microsoft-edge/eliminare-i-cookie-in-microsoft-edge-63947406-40ac-c3b8-57b9-2a946a29ae09" />
                            </ul>
                            <div className="mt-8 p-6 bg-primary-subtle border border-primary/10 rounded-3xl space-y-4">
                                <h3 className="text-sm font-bold uppercase tracking-widest text-accent-ink">Dettagli per Browser</h3>
                                <div className="grid grid-cols-1 md:grid-cols-2 gap-8 text-xs leading-relaxed text-ink-muted">
                                    <div className="space-y-2">
                                        <p className="font-bold">Firefox:</p>
                                        <p>Gestione: Pannello Privacy in Impostazioni. &Egrave; possibile inibire il tracciamento e gestire singolarmente i cookie di terze parti.</p>
                                    </div>
                                    <div className="space-y-2">
                                        <p className="font-bold">Safari:</p>
                                        <p>Gestione: Preferenze - Privacy. &Egrave; possibile bloccare tutti i cookie o rimuoverli selettivamente.</p>
                                    </div>
                                </div>
                            </div>
                        </section>
                    </div>

                    <footer className="pt-20 border-t border-line flex flex-col md:flex-row justify-between items-center gap-6">
                        <div className="flex flex-wrap items-center gap-6">
                            <Link href="/privacy" className="text-xs font-bold uppercase tracking-widest text-ink-subtle hover:text-accent-ink transition-colors">Privacy Policy</Link>
                            <Link href="/terms" className="text-xs font-bold uppercase tracking-widest text-ink-subtle hover:text-accent-ink transition-colors">Termini e Condizioni</Link>
                            <button
                                type="button"
                                onClick={() => window.dispatchEvent(new Event('open_cookie_settings'))}
                                className="text-xs font-bold uppercase tracking-widest text-ink-subtle hover:text-accent-ink transition-colors cursor-pointer"
                            >
                                Preferenze Cookie
                            </button>
                        </div>
                        {identity && <p className="text-xs text-ink-muted">&copy; {new Date().getFullYear()} {legalLine(identity)}</p>}
                    </footer>
                </motion.div>
            </main>
        </div>
    );
}

/**
 * The technical cookies the site can set. Keep in step with the code that sets
 * them: lib/cookie-manager.ts (consent), app/actions/auth-session.ts (auth-token),
 * app/api/passkey (device marker), app/api/chat/affinity-cookie.ts (chat routing),
 * the dashboard/admin sidebars, and reCAPTCHA Enterprise (Firebase App Check).
 */
const TECHNICAL_COOKIES: ReadonlyArray<{ name: string; provider: string; purpose: string; duration: string }> = [
    { name: 'syd_cookie_consent', provider: 'SYD Bioedilizia', purpose: 'Memorizza le tue scelte sui cookie.', duration: '12 mesi' },
    { name: 'auth-token', provider: 'SYD Bioedilizia', purpose: "Mantiene l'accesso all'area riservata dopo il login.", duration: '1 ora, rinnovato mentre usi il sito' },
    { name: PASSKEY_DEVICE_COOKIE, provider: 'SYD Bioedilizia', purpose: "Ricorda che su questo dispositivo hai attivato l'accesso con passkey.", duration: '400 giorni' },
    { name: BROWSER_AFFINITY_COOKIE, provider: 'SYD Bioedilizia', purpose: 'Indirizza i messaggi della chat sempre allo stesso server, così la conversazione resta coerente. Inviato solo alla chat.', duration: 'Quella impostata dal server (Google Cloud Run), oggi 30 giorni' },
    { name: 'sidebar:state', provider: 'SYD Bioedilizia', purpose: "Ricorda se il menu laterale dell'area riservata è aperto o chiuso.", duration: '7 giorni' },
    { name: 'syd_admin_sidebar', provider: 'SYD Bioedilizia', purpose: 'Ricorda se il menu laterale della console di amministrazione è aperto o chiuso (solo personale SYD).', duration: '12 mesi' },
    { name: '_GRECAPTCHA', provider: 'Google, cookie di terza parte (reCAPTCHA Enterprise)', purpose: 'Protegge il sito da bot e abusi verificando che le richieste arrivino da un browser reale.', duration: 'Stabilita da Google' },
];

function CookieCategoryItem({ title, desc, required = false }: { title: string, desc: string, required?: boolean }) {
    return (
        <div className="p-6 bg-surface border border-line rounded-[2rem] hover:border-line-strong transition-all group">
            <div className="flex justify-between items-center mb-4">
                <h3 className="text-lg font-serif italic text-accent-ink">{title}</h3>
                {required && <span className="text-xs uppercase tracking-wider font-bold text-accent-ink border border-line px-3 py-1 rounded-full">Sempre Attivo</span>}
            </div>
            <p className="text-sm text-ink-muted leading-relaxed">{desc}</p>
        </div>
    );
}

function BrowserLink({ name, url }: { name: string, url: string }) {
    return (
        <li>
            <a
                href={url}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center justify-between p-4 bg-primary-subtle border border-primary/10 rounded-2xl hover:bg-surface-muted hover:border-line-strong transition-all group"
            >
                <span className="text-sm font-bold text-ink">{name}</span>
                <ArrowLeft className="w-4 h-4 rotate-180 text-accent-ink group-hover:translate-x-0.5 transition-transform" />
            </a>
        </li>
    );
}
