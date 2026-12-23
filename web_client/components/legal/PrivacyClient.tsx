"use client";

import React from 'react';
import Link from 'next/link';
import { motion, useReducedMotion } from 'framer-motion';
import { ArrowLeft, ShieldCheck } from 'lucide-react';
import { useCompanyIdentity } from '@/components/providers/CompanyIdentityProvider';
import { fullAddress, legalAddress, legalLine, mailtoHref } from '@/lib/company-info/format';
import { M3Duration, M3EasingFM } from '@/lib/m3-motion';

const H3 = "font-bold text-ink uppercase tracking-widest text-sm border-l-2 border-accent pl-4";
const MAIL_LINK = "text-accent-ink hover:underline decoration-accent-ink";

export function PrivacyClient() {
    const reduceMotion = useReducedMotion();
    // The data controller is the company of the company info (admin console), never a fixed text.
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
                        <ShieldCheck className="w-5 h-5 text-accent-ink" />
                        <span className="text-sm font-serif italic text-ink-muted">Syd Bioedilizia - Legal</span>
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
                            Privacy <span className="text-primary-ink italic">Policy</span>
                        </h1>
                        <p className="mt-6 text-ink-subtle font-medium tracking-[0.2em] uppercase text-xs">
                            Ultimo aggiornamento: 23 Dicembre 2026
                        </p>
                    </header>

                    {/* Content */}
                    <div className="prose max-w-3xl space-y-10 text-ink leading-relaxed font-normal">
                        <p className="text-lg leading-relaxed first-letter:text-5xl first-letter:font-serif first-letter:text-accent-ink first-letter:mr-3 first-letter:float-left">
                            La presente informativa privacy, resa ai sensi dell&apos;art. 13 del Regolamento generale sulla protezione dei dati UE 2016/679 (&quot;GDPR&quot;), contiene informazioni sul trattamento dei dati personali dell&apos;utente forniti durante la navigazione oppure in fase di compilazione di form presenti all&apos;interno del sito web (di seguito &quot;Sito web&quot;) come meglio specificato di seguito.
                        </p>

                        <section className="space-y-6">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Il Titolare del trattamento</h2>
                            {identity && (
                                <p>
                                    Titolare del trattamento &egrave; <strong>{identity.legal_name}</strong>, P.IVA {identity.vat_id},{' '}
                                    {legalAddress(identity)
                                        ? `con sede legale in ${legalAddress(identity)} e sede operativa in ${fullAddress(identity)}`
                                        : `con sede operativa in ${fullAddress(identity)}`}.
                                    Per qualsiasi richiesta relativa ai dati personali puoi scrivere a{' '}
                                    <a href={mailtoHref(identity.email)} className={MAIL_LINK}>{identity.email}</a>{' '}
                                    o telefonare al {identity.phone}.
                                </p>
                            )}
                        </section>

                        <section className="space-y-6">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Dati personali trattati</h2>
                            <div className="space-y-4">
                                <h3 className={H3}>a) Dati di navigazione</h3>
                                <p>
                                    I sistemi che fanno funzionare il Sito web acquisiscono alcuni dati la cui trasmissione è implicita nell&apos;uso di Internet (indirizzo IP, tipo di browser e dispositivo, pagine visitate, data e ora della richiesta). Li usiamo per garantire il funzionamento e la sicurezza del Sito, prevenire abusi e ricavare statistiche aggregate sull&apos;uso.
                                </p>
                                <p className="p-4 bg-primary-subtle rounded-2xl border border-primary/10 italic text-sm">
                                    Con riferimento ai dati personali raccolti tramite cookie, si prega di prendere visione della <Link href="/cookie-policy" className="text-accent-ink hover:underline decoration-accent-ink">Cookie Policy</Link>.
                                </p>
                                <h3 className={`${H3} mt-8`}>b) Account utente</h3>
                                <p>
                                    Se crei un account: indirizzo e-mail, nome, eventuale foto profilo e, se scegli l&apos;accesso biometrico, la chiave pubblica della passkey, il tipo di dispositivo (ad esempio «iPhone») e le date di attivazione e di ultimo uso. I dati biometrici restano sul tuo dispositivo e non ci vengono mai trasmessi.
                                </p>
                                <h3 className={`${H3} mt-8`}>c) Assistente virtuale, foto e preventivi</h3>
                                <p>
                                    I messaggi che scrivi all&apos;assistente virtuale, le foto e le planimetrie che carichi, i rendering generati e i dati delle richieste di preventivo: descrizione dei lavori, ambienti, metrature e i recapiti che decidi di lasciarci (nome, e-mail, telefono). Ti chiediamo di non inserire nella chat dati non necessari, in particolare dati sulla salute o dati di altre persone.
                                </p>
                                <h3 className={`${H3} mt-8`}>d) Dettatura vocale in chat</h3>
                                <p>
                                    Se utilizzi la dettatura vocale, l&apos;audio registrato tramite il microfono del dispositivo viene elaborato esclusivamente in memoria per la trascrizione automatica in testo tramite Google Cloud Vertex AI (Gemini 3.5 Transcribe, area europea) e non viene salvato né conservato sui nostri server o archivi. Solo il testo che scegli esplicitamente di inviare entra nella conversazione ed è soggetto ai normali tempi di conservazione della chat. Ti chiediamo di non dettare dati non necessari, in particolare dati sulla salute o dati di altre persone.
                                </p>
                                <h3 className={`${H3} mt-8`}>e) Recensioni</h3>
                                <p>
                                    Se lasci una recensione: nome, località, testo e valutazione. Vengono pubblicate sul Sito solo dopo la nostra approvazione.
                                </p>
                            </div>
                        </section>

                        <section className="space-y-8">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Finalità e basi giuridiche del trattamento</h2>
                            <div className="grid gap-6">
                                {[
                                    { purpose: "consentire la navigazione sul Sito web e la gestione dell'account;", basis: "esecuzione di un contratto o di misure precontrattuali richieste dall'utente (art. 6.1.b GDPR)." },
                                    { purpose: "rispondere alle richieste di informazioni e assistenza, anche tramite l'assistente virtuale basato su intelligenza artificiale;", basis: "misure precontrattuali richieste dall'utente (art. 6.1.b GDPR)." },
                                    { purpose: "elaborare rendering e preventivi e ricontattare l'utente per i lavori richiesti;", basis: "misure precontrattuali richieste dall'utente (art. 6.1.b GDPR)." },
                                    { purpose: "pubblicare le recensioni inviate dagli utenti;", basis: "consenso dell'utente, revocabile in qualsiasi momento (art. 6.1.a GDPR)." },
                                    { purpose: "proteggere il Sito da abusi, accessi automatizzati e attacchi informatici;", basis: "legittimo interesse del Titolare alla sicurezza del servizio (art. 6.1.f GDPR)." },
                                    { purpose: "misurare in forma aggregata l'uso e le prestazioni del Sito;", basis: "consenso dell'utente espresso tramite il banner cookie, ove richiesto (art. 6.1.a GDPR)." },
                                    { purpose: "adempiere agli obblighi di legge, contabili e fiscali;", basis: "obbligo legale (art. 6.1.c GDPR)." },
                                ].map((item, i) => (
                                    <div key={i} className="flex gap-4 items-start p-4 hover:bg-surface rounded-2xl transition-colors">
                                        <span className="text-accent-ink font-serif italic text-xl">0{i + 1}.</span>
                                        <div className="text-sm pt-1 space-y-1">
                                            <p>{item.purpose}</p>
                                            <p className="text-ink-muted">Base giuridica: {item.basis}</p>
                                        </div>
                                    </div>
                                ))}
                            </div>
                            <p className="text-sm border-t border-line pt-6 text-ink-muted">
                                Il conferimento dei dati per account, assistente e preventivi è facoltativo, ma senza di essi non possiamo fornire il servizio richiesto. Non prendiamo decisioni basate unicamente su trattamenti automatizzati che producano effetti giuridici sull&apos;utente: i preventivi elaborati con l&apos;aiuto dell&apos;intelligenza artificiale sono stime indicative, verificate da una persona prima dell&apos;invio definitivo.
                            </p>
                        </section>

                        <section className="space-y-6">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Tempo di conservazione</h2>
                            <ul className="list-disc list-inside space-y-2 text-sm">
                                <li><strong>Account, conversazioni, foto e rendering</strong>: finché l&apos;account è attivo. Dopo 12 mesi di inattività ti avvisiamo via e-mail; a 13 mesi l&apos;account viene disattivato; a 24 mesi conversazioni e dati personali vengono cancellati o resi anonimi e l&apos;account eliminato. Puoi chiederne la cancellazione in qualsiasi momento.</li>
                                <li><strong>Registrazioni vocali (dettatura in chat)</strong>: nessuna conservazione; l&apos;audio è elaborato in tempo reale in memoria e scartato immediatamente al termine della trascrizione.</li>
                                <li><strong>Richieste di preventivo</strong>: per il tempo necessario a gestire la richiesta e, se segue un contratto, per 10 anni come previsto dalla normativa civilistica e fiscale.</li>
                                <li><strong>Recensioni</strong>: finché restano pubblicate o fino alla revoca del consenso.</li>
                                <li><strong>Dati di navigazione e log di sicurezza</strong>: per il periodo strettamente necessario, di norma non oltre 12 mesi, salvo necessità di accertare illeciti.</li>
                            </ul>
                        </section>

                        <section className="space-y-6">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Destinatari dei dati</h2>
                            <p>
                                I dati sono trattati da personale autorizzato del Titolare e da fornitori che agiscono come responsabili del trattamento (art. 28 GDPR):
                            </p>
                            <ul className="list-disc list-inside space-y-2 text-sm text-ink-muted">
                                <li>Google (Firebase Authentication, Cloud Firestore, Cloud Storage, App Check e reCAPTCHA, Cloud Run, Vertex AI / Gemini per l&apos;assistente virtuale, la trascrizione vocale e i rendering, Model Armor per il filtro dei contenuti, Gmail per l&apos;invio delle e-mail);</li>
                                <li>Vercel Inc. (hosting del Sito, Vercel Analytics e Speed Insights);</li>
                                <li>Pinecone Systems Inc. (ricerca nel prezzario usato per i preventivi; non riceve dati personali dell&apos;utente);</li>
                                <li>professionisti e consulenti (contabili, legali, amministrativi) e, se necessario, autorità ed enti pubblici in forza di legge.</li>
                            </ul>
                            <p className="text-sm">I dati non sono venduti né ceduti a terzi per finalità di marketing.</p>
                        </section>

                        <section className="space-y-6">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Trasferimento dei dati all&apos;estero</h2>
                            <p>
                                Alcuni fornitori hanno sede negli Stati Uniti o possono trattare dati fuori dall&apos;Unione Europea. In questi casi il trasferimento si basa sulla decisione di adeguatezza EU-US Data Privacy Framework, per i fornitori certificati, oppure sulle clausole contrattuali tipo approvate dalla Commissione Europea (art. 46 GDPR).
                            </p>
                        </section>

                        <section className="space-y-6">
                            <h2 className="text-2xl font-serif text-accent-ink italic">Diritti dell&apos;interessato</h2>
                            <p>
                                Ai sensi degli artt. 15–22 del GDPR puoi in qualsiasi momento chiedere l&apos;accesso ai tuoi dati, la rettifica, la cancellazione, la limitazione del trattamento e la portabilità, e opporti al trattamento basato sul legittimo interesse. Se il trattamento si basa sul consenso, puoi revocarlo in qualsiasi momento, senza effetti sulla liceità del trattamento precedente. Per esercitare i tuoi diritti{' '}
                                {identity ? (
                                    <>scrivi a <a href={mailtoHref(identity.email)} className={MAIL_LINK}>{identity.email}</a></>
                                ) : 'contatta il Titolare del trattamento'}.
                            </p>
                            <p>
                                Hai inoltre il diritto di proporre reclamo al Garante per la protezione dei dati personali (
                                <a href="https://www.garanteprivacy.it" target="_blank" rel="noopener noreferrer" className={MAIL_LINK}>www.garanteprivacy.it</a>
                                ) o all&apos;autorità di controllo del Paese UE in cui risiedi o lavori.
                            </p>
                        </section>
                    </div>

                    <footer className="pt-20 border-t border-line flex flex-col md:flex-row justify-between items-center gap-6">
                        <div className="flex flex-wrap items-center gap-6">
                            <Link href="/cookie-policy" className="text-xs font-bold uppercase tracking-widest text-ink-subtle hover:text-accent-ink transition-colors">Cookie Policy</Link>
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
