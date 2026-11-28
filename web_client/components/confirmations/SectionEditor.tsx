'use client';

import { useState } from 'react';
import { useConfirmationMutation } from '@/hooks/use-confirmations';
import { describeApiError } from '@/lib/api-client';
import type { ConfirmationUpdate, SectionState } from '@/types/confirmation';
import { ConfirmationSection } from './ConfirmationSection';
import { type SaveOrigin, voiceConfirmed } from './pending';

/**
 * One section of the summary on its own (the room sheet, card-recap PR C): "Da completare" with its
 * "Conferma", and each summary voice with its "Modifica", one open at a time. Same saves as the
 * card (the card and the sheet are read again after each), without the card's send button.
 */
export function SectionEditor({
  projectId,
  section,
  editable,
}: {
  projectId: string;
  section: SectionState;
  editable: boolean;
}) {
  const mutation = useConfirmationMutation(projectId);
  const [editing, setEditing] = useState<string | null>(null);
  // The voice just closed: its "Modifica" gets the focus back.
  const [closed, setClosed] = useState<string | null>(null);
  const [origin, setOrigin] = useState<SaveOrigin | null>(null);
  const [announcement, setAnnouncement] = useState('');

  // A voice the chat changed meanwhile (now to complete, or gone) does not stay open.
  const open = editing && editable && voiceConfirmed(section, editing) ? editing : null;
  if (editing && !open) setEditing(null);

  const confirm = (update: ConfirmationUpdate, voice: string | null) => {
    const finished = open;
    setOrigin({ section: section.section_key, voice });
    setAnnouncement('Salvataggio…');
    mutation.mutate(
      { sectionKey: section.section_key, update },
      {
        onSuccess: (result) => {
          setEditing(null);
          setClosed(finished);
          setAnnouncement(result.recalculated ? 'Confermato. Stima aggiornata.' : 'Confermato.');
        },
        onError: () => setAnnouncement(''),
      },
    );
  };

  return (
    <div className="space-y-3">
      <ConfirmationSection
        section={{ ...section, label: null }}
        editable={editable}
        saving={mutation.isPending ? origin : null}
        locked={mutation.isPending}
        onConfirm={confirm}
        editingVoice={open}
        editingElsewhere={open !== null}
        restoreVoice={closed}
        onRestored={() => setClosed(null)}
        onEdit={(voice) => {
          setClosed(null);
          setEditing(voice);
        }}
        onCancelEdit={() => {
          mutation.reset();
          setClosed(open);
          setEditing(null);
        }}
      />
      {mutation.isError && (
        <p role="alert" className="text-sm text-danger-ink">
          {describeApiError(mutation.error)}
        </p>
      )}
      <p role="status" aria-live="polite" className="sr-only">
        {announcement}
      </p>
    </div>
  );
}
