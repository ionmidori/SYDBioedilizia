'use client';

import { useId, useState } from 'react';
import { ArrowRight, Send } from 'lucide-react';
import { SubmitQuoteDialog } from '@/components/dashboard/SubmitQuoteDialog';
import { Button } from '@/components/ui/button';
import { useConfirmationMutation, useConfirmations } from '@/hooks/use-confirmations';
import { useHouseQuote } from '@/hooks/use-house-quote';
import { describeApiError } from '@/lib/api-client';
import type { ConfirmationResult, ConfirmationUpdate, SectionState } from '@/types/confirmation';
import { GENERAL_ROOM_ID } from '@/types/quote';
import { ConfirmationSection } from './ConfirmationSection';
import { type SaveOrigin, voiceConfirmed, voiceContent } from './pending';

/** A confirmed section is worth showing only if there is something in it to change. */
const hasContent = (section: SectionState) =>
  section.measures.length + section.element_choices.length + section.package_choices.length + section.windows.length >
  0;

const ROOMS = new Intl.ListFormat('it', { type: 'conjunction' });

/** A section that is a room of its own: "Generale" and the chat of a project without rooms have no sheet. */
const isRoomSection = (section: SectionState) => section.label !== null && section.section_key !== GENERAL_ROOM_ID;

/**
 * Why the estimate was not updated: the rooms still missing a measure. Named only when every one
 * of the `total` blocked sections has a name (a project without rooms has none).
 */
function blockedNote(sections: readonly SectionState[], total = sections.length): string {
  const rooms = sections.flatMap((section) => (section.label === null ? [] : [section.label]));
  return rooms.length > 0 && rooms.length === total
    ? `Stima non aggiornata: manca una misura in ${ROOMS.format(rooms)}.`
    : 'Stima non aggiornata: manca ancora una misura.';
}

/** Why "Invia richiesta" waits: the rooms with something to complete (named when all have a name). */
function completeNote(sections: readonly SectionState[]): string {
  const rooms = sections.flatMap((section) => (section.label === null ? [] : [section.label]));
  return rooms.length > 0 && rooms.length === sections.length
    ? `Completa le misure di ${ROOMS.format(rooms)}.`
    : 'Completa le misure della richiesta.';
}

/** What a screen reader hears once a section is saved. */
function savedMessage(section: SectionState, result: ConfirmationResult): string {
  const saved = section.label === null ? 'Confermato.' : `${section.label}: confermato.`;
  if (result.recalculated) return `${saved} Stima aggiornata.`;
  if (result.blocked_sections.length === 0) return saved;
  const blocked = result.state.sections.filter((s) => result.blocked_sections.includes(s.section_key));
  return `${saved} ${blockedNote(blocked, result.blocked_sections.length)}`;
}

/** The confirmed voice the client opened to change (one at a time, in the whole card). */
interface VoiceRef {
  section: string;
  voice: string;
}

/** The voice open for changes, with what its row held when it was opened (`voiceContent`). */
interface OpenVoice extends VoiceRef {
  was: string;
}

/**
 * The summary of the request of a signed-in client (Phase 140 step 3; card-recap flow, PR A). It
 * reads and writes by itself: the chat draws it under the agent's reply, the client area can draw
 * it too. Never an amount: only the precision of the estimate. What the client said and what the
 * code computed is accepted; only what is missing is asked, on top under "Da completare", with one
 * "Conferma". Everything else is a summary, each voice with its own "Modifica" while the quote is a
 * draft. Its "Invia richiesta" button is the only way the request reaches the team: the click is the
 * consent (U1). Nothing when there is nothing to show, or when the state cannot be read (a guest
 * gets 403).
 */
export function ConfirmationCard({
  projectId,
  onAllConfirmed,
  onQuoteSent,
  onProposalSent,
  onOpenRoom,
}: {
  projectId: string;
  /**
   * Called once, by the save that closes the card: it left nothing to confirm and no estimate blocked
   * (the chat then restarts the agent by itself). Never for a change to something already confirmed.
   */
  onAllConfirmed?: () => void;
  /** Called once the "Invia richiesta" button sent the request (not when it was already with the team). */
  onQuoteSent?: () => void;
  /** Called once the button sent the change waiting for the client (`proposal_pending`, not a duplicate). */
  onProposalSent?: () => void;
  /** Opens the sheet of a room (card-recap PR C): each room section gets a light "Apri scheda <stanza>". */
  onOpenRoom?: (roomId: string) => void;
}) {
  const sendHintId = useId();
  const { data } = useConfirmations(projectId);
  const { data: quote } = useHouseQuote(projectId);
  const mutation = useConfirmationMutation(projectId);
  const [sendOpen, setSendOpen] = useState(false);
  const [editing, setEditing] = useState<OpenVoice | null>(null);
  // The voice just closed: its "Modifica" gets the focus back.
  const [closed, setClosed] = useState<VoiceRef | null>(null);
  // Which button saved: only that one says "Salvo…".
  const [origin, setOrigin] = useState<SaveOrigin | null>(null);
  // Read by a screen reader: the save, then its result (a failure is the alert below).
  const [announcement, setAnnouncement] = useState('');
  // The sections the last save left without a recomputed estimate.
  const [blocked, setBlocked] = useState<readonly string[]>([]);

  // A change asked in the chat while the admin has the quote waits for the button (decision of
  // 2 Dec 2026). Kept while the dialog is open: after the send the card no longer has it.
  const [sendingProposal, setSendingProposal] = useState(false);
  const proposalPending = data?.proposal_pending === true;
  if (!sendOpen && sendingProposal !== proposalPending) setSendingProposal(proposalPending);

  // The dialog stays mounted whatever the card shows: after the send the card is read again as
  // read-only and would otherwise take the "Richiesta inviata" message away with it.
  const dialog = (
    <SubmitQuoteDialog
      open={sendOpen}
      onOpenChange={setSendOpen}
      projectId={projectId}
      proposal={sendingProposal}
      onSent={(result) => {
        if (result.duplicate) return;
        if (sendingProposal) onProposalSent?.();
        else onQuoteSent?.();
      }}
    />
  );
  // Which windows the draft counts as standard ones: said again where the client sends it.
  const windowNotice = data?.editable ? data.window_notice : '';
  const sendBlock = (hint: string | null, enabled: boolean) => (
    <div className="space-y-1.5 border-t border-line pt-3">
      {windowNotice && <p className="text-xs text-ink-muted">{windowNotice}</p>}
      {/* aria-disabled, not disabled: the button stays focusable and its reason is read with it. */}
      <Button
        type="button"
        className="h-11 w-full gap-2 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 aria-disabled:hover:bg-primary"
        aria-disabled={!enabled || undefined}
        aria-describedby={hint ? sendHintId : undefined}
        onClick={() => enabled && setSendOpen(true)}
      >
        <Send aria-hidden="true" className="size-4" />
        Invia richiesta
      </Button>
      {hint && (
        <p id={sendHintId} className="text-xs text-ink-muted">
          {hint}
        </p>
      )}
    </div>
  );
  // A draft with works and no section to show (the spec could not be saved, or the card could not be
  // read): the agent points to the button anyway, so the card keeps just the button.
  const draftWithWork = quote != null && quote.status === 'draft' && quote.items.length > 0;
  const sendOnly = (
    <section
      aria-label="Riepilogo della richiesta"
      data-testid="confirmation-card"
      className="not-prose w-full max-w-md space-y-4 rounded-2xl border border-line bg-surface-muted p-4 shadow-1"
    >
      <p className="text-sm font-semibold text-ink">Riepilogo della richiesta</p>
      {sendBlock(null, !mutation.isPending)}
    </section>
  );

  // The change waiting for the button: only the button, the sections stay read-only.
  const proposalBlock = (
    <div className="space-y-2">
      <p className="text-sm text-ink">La modifica è pronta.</p>
      {sendBlock(null, true)}
    </div>
  );

  const proposalOnly = (
    <section
      aria-label="Riepilogo della richiesta"
      data-testid="confirmation-card"
      className="not-prose w-full max-w-md space-y-4 rounded-2xl border border-line bg-surface-muted p-4 shadow-1"
    >
      <p className="text-sm font-semibold text-ink">Riepilogo della richiesta</p>
      {proposalBlock}
    </section>
  );

  if (!data) {
    return (
      <>
        {draftWithWork && sendOnly}
        {dialog}
      </>
    );
  }
  // Once the quote is with the team nothing can be changed here: only what is still pending is shown.
  const shown = data.sections.filter((section) => section.pending || (data.editable && hasContent(section)));
  // Only a confirmed voice of a section on screen, while the quote is a draft, can be open: if the
  // chat proposes another value, or the voice is gone, nothing stays locked.
  const editedSection = shown.find((section) => section.section_key === editing?.section);
  // Nor on a row that changed under it, once the save in flight (which changes it) is over.
  const open =
    editing &&
    data.editable &&
    editedSection &&
    voiceConfirmed(editedSection, editing.voice) &&
    (mutation.isPending || voiceContent(editedSection, editing.voice) === editing.was)
      ? editing
      : null;
  // What is no longer open must not reopen when the voice comes back.
  if (editing && !open) setEditing(null);
  // Beside the card, always in the same place: a live region added together with its text is not
  // read, and the last save can close the card while its result is still to be said.
  const liveRegion = (
    <p role="status" aria-live="polite" className="sr-only">
      {announcement}
    </p>
  );
  // Nothing to confirm or change: the card stays only to say how precise the estimate is, or why
  // the last save failed (the team took the quote meanwhile: the read-only card shows nothing else).
  if (shown.length === 0 && !mutation.isError && !(mutation.isSuccess && data.precision !== null)) {
    return (
      <>
        {/* One slot for either card: the dialog after it keeps its place (and its message). */}
        {data.editable ? draftWithWork && sendOnly : proposalPending && proposalOnly}
        {dialog}
        {announcement && liveRegion}
      </>
    );
  }

  const saving = mutation.isPending ? origin : null;
  // "Invia richiesta": the card is a draft, nothing to complete, the request has works (U1).
  const toComplete = data.sections.filter((section) => section.pending);
  let sendHint: string | null = null;
  if (toComplete.length > 0) sendHint = completeNote(toComplete);
  else if (open) sendHint = 'Chiudi prima la modifica aperta.';
  else if (quote !== undefined && (quote === null || quote.items.length === 0)) {
    sendHint = 'La richiesta non ha ancora lavorazioni.';
  }
  const canSend = sendHint === null && quote != null && !mutation.isPending;
  // Only what still misses a measure: a section confirmed since (from the chat too) drops out.
  const stillBlocked = data.sections.filter((section) => section.pending && blocked.includes(section.section_key));

  const confirm = (section: SectionState, update: ConfirmationUpdate, voice: string | null) => {
    const finished = open;
    // Only a save that closes a card with something still to confirm is "the last one".
    const hadPending = data.sections.some((s) => s.pending);
    setOrigin({ section: section.section_key, voice });
    setAnnouncement('Salvataggio…');
    mutation.mutate(
      { sectionKey: section.section_key, update },
      {
        onSuccess: (result) => {
          setEditing(null);
          setClosed(finished);
          setBlocked(result.recalculated ? [] : result.blocked_sections);
          setAnnouncement(savedMessage(section, result));
          if (hadPending && result.blocked_sections.length === 0 && result.state.sections.every((s) => !s.pending)) {
            onAllConfirmed?.();
          }
        },
        onError: () => setAnnouncement(''),
      },
    );
  };
  const cancel = () => {
    // The error of a failed save belongs to the voice just closed.
    mutation.reset();
    setClosed(open);
    setEditing(null);
  };

  return (
    <>
      <section
        aria-label="Riepilogo della richiesta"
        data-testid="confirmation-card"
        className="not-prose w-full max-w-md space-y-4 rounded-2xl border border-line bg-surface-muted p-4 shadow-1"
      >
        <p className="text-sm font-semibold text-ink">Riepilogo della richiesta</p>
        {shown.map((section) => (
          <ConfirmationSection
            key={section.section_key}
            section={section}
            editable={data.editable}
            saving={saving?.section === section.section_key ? saving : null}
            locked={mutation.isPending}
            onConfirm={(update, voice) => confirm(section, update, voice)}
            editingVoice={open?.section === section.section_key ? open.voice : null}
            editingElsewhere={open !== null}
            restoreVoice={closed?.section === section.section_key ? closed.voice : null}
            onRestored={() => setClosed(null)}
            onEdit={(voice) => {
              setClosed(null);
              setEditing({ section: section.section_key, voice, was: voiceContent(section, voice) });
            }}
            onCancelEdit={cancel}
            headerAction={
              onOpenRoom && isRoomSection(section) ? (
                <Button
                  type="button"
                  variant="link"
                  size="sm"
                  className="h-11 gap-1 px-1 md:h-9"
                  onClick={() => onOpenRoom(section.section_key)}
                >
                  Apri scheda {section.label}
                  <ArrowRight aria-hidden="true" className="size-4" />
                </Button>
              ) : undefined
            }
          />
        ))}
        {!data.editable && shown.length > 0 && (
          <p className="text-xs text-ink-muted">Per cambiare qualcosa scrivi in chat.</p>
        )}
        {!data.editable && proposalPending && proposalBlock}
        {mutation.isError && (
          <p role="alert" className="text-sm text-danger-ink">
            {describeApiError(mutation.error)}
          </p>
        )}
        {stillBlocked.length > 0 && <p className="text-xs text-warning-ink">{blockedNote(stillBlocked)}</p>}
        {data.precision !== null && (
          <p className="text-sm font-medium text-success-ink">Stima precisa al {data.precision} %</p>
        )}
        {data.editable && sendBlock(sendHint, canSend)}
      </section>
      {dialog}
      {liveRegion}
    </>
  );
}
