'use client';

import { useState } from 'react';
import { Loader2, ShieldCheck, TriangleAlert } from 'lucide-react';

import { ErrorBanner } from '@/components/admin/dossier/ErrorBanner';
import { formatDateTime } from '@/components/admin/quote-status';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { useGdprStatus, useRunGdprLifecycle } from '@/hooks/admin/use-admin';
import type { RetentionSummary } from '@/types/admin-content';

function GdprSkeleton() {
  return (
    <div role="status" aria-label="Caricamento" className="space-y-4">
      <div className="grid md:grid-cols-2 gap-4">
        <Skeleton className="h-36 w-full rounded-2xl" />
        <Skeleton className="h-36 w-full rounded-2xl" />
      </div>
      <Skeleton className="h-44 w-full rounded-2xl" />
    </div>
  );
}

/**
 * Outcome of the retention phase: data past its retention period, erased.
 * Orphaned remains are only counted until their purge is switched on.
 */
function RetentionOutcome({ retention, failed }: { retention: RetentionSummary | null; failed: boolean }) {
  if (!retention) {
    return failed ? (
      <p className="text-sm text-warning-ink" data-testid="gdpr-retention">
        La pulizia dei dati scaduti non è stata eseguita (vedi errori).
      </p>
    ) : null;
  }
  return (
    <div className="space-y-2" data-testid="gdpr-retention">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-primary-ink">Pulizia dei dati scaduti</h3>
      {!retention.orphans_applied && (
        <p className="text-xs text-warning-ink">
          Residui orfani: solo conteggiati, non cancellati. La loro pulizia va attivata dopo aver verificato i numeri.
        </p>
      )}
      <dl className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-center">
        {(
          [
            ['Sessioni ospite (oltre 30 giorni)', retention.guest_sessions],
            ['Residui orfani', retention.orphans],
            ['Preventivi oltre i 10 anni', retention.expired_holds],
          ] as const
        ).map(([label, value]) => (
          <div key={label} className="flex flex-col-reverse rounded-xl border border-line py-2">
            <dt className="text-xs text-ink-muted">{label}</dt>
            <dd className="text-2xl font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      <ul className="space-y-1 text-xs text-ink-muted">
        {retention.orphans_kept > 0 && (
          <li>{retention.orphans_kept} residui di account registrati lasciati intatti.</li>
        )}
        {retention.made_permanent > 0 && (
          <li>{retention.made_permanent} sessioni di utenti registrati con una scadenza da ospite: scadenza rimossa.</li>
        )}
        {retention.truncated && <li className="text-warning-ink">Parziale: il resto alla prossima esecuzione.</li>}
      </ul>
    </div>
  );
}

/**
 * GDPR pipeline monitor: real `erasure_jobs` status counts (zero PII), latest
 * lifecycle run telemetry, inactivity phases, and manual trigger.
 */
export function GdprMonitor() {
  const status = useGdprStatus();
  const run = useRunGdprLifecycle();
  const [confirmOpen, setConfirmOpen] = useState(false);

  const erasureJobs = status.data?.erasure_jobs ?? { running: 0, failed: 0, completed: 0 };
  const lastRun = status.data?.last_run ?? null;

  return (
    <section className="space-y-5" aria-labelledby="gdpr-title" data-testid="gdpr">
      <div>
        <h1 id="gdpr-title" className="text-2xl font-semibold tracking-tight text-ink">
          GDPR &amp; Privacy
        </h1>
        <p className="text-sm text-ink-muted">
          Controllo automatico degli account inattivi e pulizia dei dati scaduti. Parte da solo ogni domenica alle 03:00;
          qui puoi farlo partire subito.
        </p>
      </div>

      {status.isPending ? (
        <GdprSkeleton />
      ) : status.isError ? (
        <p role="alert" className="text-sm text-danger-ink">
          Impossibile caricare la configurazione.
        </p>
      ) : (
        <>
          {/* Real Firestore telemetry: erasure_jobs + last lifecycle run */}
          <div className="grid md:grid-cols-2 gap-4">
            <section
              className="bg-surface shadow-1 rounded-2xl p-5 border border-line space-y-3"
              data-testid="gdpr-erasure-jobs"
            >
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-ink">Cancellazioni account (erasure_jobs)</h2>
                <StatusBadge tone={erasureJobs.failed > 0 ? 'danger' : erasureJobs.running > 0 ? 'warning' : 'success'}>
                  {erasureJobs.failed > 0
                    ? `${erasureJobs.failed} fallite`
                    : erasureJobs.running > 0
                      ? `${erasureJobs.running} in corso`
                      : 'Regolare'}
                </StatusBadge>
              </div>
              <dl className="grid grid-cols-3 gap-2.5 text-center">
                {(
                  [
                    ['In corso', erasureJobs.running, erasureJobs.running > 0 ? 'text-warning-ink' : 'text-ink'],
                    ['Fallite', erasureJobs.failed, erasureJobs.failed > 0 ? 'text-danger-ink' : 'text-ink'],
                    ['Completate', erasureJobs.completed, 'text-success-ink'],
                  ] as const
                ).map(([label, value, color]) => (
                  <div key={label} className="flex flex-col-reverse rounded-xl border border-line bg-canvas py-2.5 px-2">
                    <dt className="text-xs text-ink-muted">{label}</dt>
                    <dd className={`text-2xl font-semibold tabular-nums ${color}`}>{value}</dd>
                  </div>
                ))}
              </dl>
              <p className="text-xs text-ink-subtle">
                Conteggi aggregati senza dati personali; eventuali cancellazioni incomplete vengono riprese dal ciclo successivo.
              </p>
            </section>

            <section
              className="bg-surface shadow-1 rounded-2xl p-5 border border-line space-y-3"
              data-testid="gdpr-last-run"
            >
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-ink">Ultimo ciclo registrato</h2>
                {lastRun && (
                  <StatusBadge tone={lastRun.status === 'ok' ? 'success' : 'warning'}>
                    {lastRun.status === 'ok' ? 'Completato' : 'Parziale'}
                  </StatusBadge>
                )}
              </div>
              {lastRun ? (
                <>
                  <p className="text-xs text-ink-muted">
                    Eseguito il <span className="font-medium text-ink">{formatDateTime(lastRun.ran_at)}</span>
                    {lastRun.errors_count > 0 && ` · ${lastRun.errors_count} gruppi di errori`}
                  </p>
                  <dl className="grid grid-cols-3 gap-2.5 text-center">
                    {(
                      [
                        ['Avvisati', lastRun.warned],
                        ['Disabilitati', lastRun.disabled],
                        ['Anonimizzati', lastRun.anonymized],
                      ] as const
                    ).map(([label, value]) => (
                      <div key={label} className="flex flex-col-reverse rounded-xl border border-line bg-canvas py-2.5 px-2">
                        <dt className="text-xs text-ink-muted">{label}</dt>
                        <dd className="text-xl font-semibold tabular-nums text-ink">{value}</dd>
                      </div>
                    ))}
                  </dl>
                </>
              ) : (
                <p className="text-sm text-ink-muted py-4">
                  Nessuna esecuzione registrata finora su questo ambiente.
                </p>
              )}
            </section>
          </div>

          <section className="bg-surface shadow-1 rounded-2xl p-5 border border-line" data-testid="gdpr-phases">
            <h2 className="text-sm font-semibold text-ink mb-3">Fasi del ciclo di vita</h2>
            <ol className="space-y-2 text-sm">
              {status.data.phases.map((phase) => (
                <li key={phase.phase} className="flex flex-wrap gap-3">
                  <span className="font-semibold tabular-nums text-primary-ink">Fase {phase.phase}</span>
                  <span className="tabular-nums text-ink-muted">{phase.months_inactive} mesi senza attività</span>
                  <span>{phase.action}</span>
                </li>
              ))}
            </ol>
            <p className="mt-3 inline-flex items-center gap-1.5 text-xs text-ink-muted" data-testid="gdpr-scheduler">
              <ShieldCheck className="w-3.5 h-3.5" aria-hidden="true" />
              {status.data.scheduler_secret_configured
                ? 'Il job automatico è configurato.'
                : 'Il job automatico NON è configurato (manca il segreto sul server).'}
            </p>
          </section>

          <div className="space-y-3">
            <button
              type="button"
              onClick={() => {
                run.reset();
                setConfirmOpen(true);
              }}
              disabled={run.isPending}
              data-testid="gdpr-run"
              className="inline-flex min-h-11 items-center gap-2 px-4 rounded-xl bg-primary hover:bg-primary-hover text-on-primary text-sm font-medium transition-colors select-none touch-manipulation disabled:opacity-50 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
            >
              {run.isPending && <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />}
              Esegui ora
            </button>
            {run.isPending && (
              <p className="text-sm text-ink-muted">In corso: può richiedere fino a un minuto. Non chiudere la pagina.</p>
            )}
            <ErrorBanner error={run.error} />
          </div>

          {run.data && (
            <section className="bg-surface shadow-1 rounded-2xl p-5 border border-line space-y-3" data-testid="gdpr-result">
              <h2 className="text-sm font-semibold text-ink">Risultato</h2>
              <p className={run.data.status === 'ok' ? 'text-sm text-success-ink' : 'text-sm text-warning-ink'}>
                {run.data.status === 'ok' ? 'Completato senza errori.' : 'Completato con errori parziali.'}
              </p>
              <dl className="grid grid-cols-3 gap-3 text-center">
                {(
                  [
                    ['Avvisati (fase 1)', run.data.warned],
                    ['Disabilitati (fase 2)', run.data.disabled],
                    ['Anonimizzati (fase 3)', run.data.anonymized],
                  ] as const
                ).map(([label, value]) => (
                  <div key={label} className="flex flex-col-reverse rounded-xl border border-line py-2">
                    <dt className="text-xs text-ink-muted">{label}</dt>
                    <dd className="text-2xl font-semibold tabular-nums">{value}</dd>
                  </div>
                ))}
              </dl>
              <RetentionOutcome
                retention={run.data.retention}
                failed={run.data.errors.some((message) => message.startsWith('retention'))}
              />
              {run.data.errors.length > 0 && (
                <ul className="space-y-1 text-sm text-warning-ink" data-testid="gdpr-errors">
                  {run.data.errors.map((message) => (
                    <li key={message} className="flex items-center gap-2">
                      <TriangleAlert className="w-4 h-4 shrink-0" aria-hidden="true" /> {message}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
        </>
      )}

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent className="max-w-md bg-surface border-line text-ink">
          <DialogHeader>
            <DialogTitle>Eseguire il controllo ora?</DialogTitle>
            <DialogDescription>
              Gli utenti inattivi riceveranno l&apos;email di avviso, gli account oltre la soglia saranno disabilitati e i dati
              personali dopo 24 mesi saranno anonimizzati; i dati scaduti (sessioni ospite e cestino oltre 30 giorni,
              preventivi oltre i 10 anni) saranno eliminati. Anonimizzazione ed eliminazione non si possono annullare.
            </DialogDescription>
          </DialogHeader>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setConfirmOpen(false)}
              className="min-h-11 px-4 rounded-xl border border-line text-sm hover:bg-surface-muted transition-colors select-none touch-manipulation cursor-pointer"
            >
              Annulla
            </button>
            <button
              type="button"
              onClick={() => {
                setConfirmOpen(false);
                run.mutate();
              }}
              data-testid="gdpr-confirm"
              className="min-h-11 px-4 rounded-xl bg-primary hover:bg-primary-hover text-on-primary text-sm font-medium transition-colors select-none touch-manipulation cursor-pointer"
            >
              Esegui
            </button>
          </div>
        </DialogContent>
      </Dialog>
    </section>
  );
}
