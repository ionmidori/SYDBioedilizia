import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import type { ConfirmationUpdate, SectionState } from '@/types/confirmation';
import { ConfirmedRow } from './ConfirmedRow';
import { PROBLEM_HINT, buildDraft, reconcileDraft } from './draft';
import { MeasureField } from './MeasureField';
import {
  NEW_WINDOW_VOICE,
  type SaveOrigin,
  canAddWindow,
  choiceVoice,
  measurePending,
  measureVoice,
  packageChoiceVoice,
  windowVoice,
} from './pending';
import { ChoiceRowEditor, MeasureRowEditor, PackageChoiceRowEditor, WindowRowEditor } from './RowEditor';
import {
  NO_VALUE_LABEL,
  SOURCE_LABEL,
  capitalize,
  formatMeasure,
  measureName,
  packageChoiceNote,
  splitUnit,
  windowRowText,
} from './text';

interface ConfirmationSectionProps {
  section: SectionState;
  editable: boolean;
  /** What of this section is being saved, if anything: only that button says "Salvo…". */
  saving: SaveOrigin | null;
  /** A confirmation is in flight (this section or another): nothing else is sent meanwhile. */
  locked: boolean;
  /** `voice`: the summary voice saved on its own; `null`: what is still to complete, together. */
  onConfirm: (update: ConfirmationUpdate, voice: string | null) => void;
  /** The summary voice of this section being changed, if any. */
  editingVoice: string | null;
  /** Some voice (of this or another section) is open: no other one can be opened. */
  editingElsewhere: boolean;
  /** The voice just closed: its "Modifica" gets the focus back. */
  restoreVoice: string | null;
  onRestored: () => void;
  onEdit: (voice: string) => void;
  onCancelEdit: () => void;
  /** Beside the section's name: a secondary action (the card's "Apri scheda <stanza>"). */
  headerAction?: ReactNode;
}

/** The fields still to complete, as the client left them, and the server values they were reconciled with. */
interface Fields {
  from: string;
  values: Record<string, string>;
  touched: ReadonlySet<string>;
}

const OPEN_EDIT_HINT = 'Chiudi prima la modifica aperta.';

/** Adds a row of windows; it gets the focus back once its editor, or a row taken out, is gone. */
function AddWindowButton({
  disabled,
  restoreFocus,
  onRestored,
  onAdd,
}: {
  disabled: boolean;
  restoreFocus: boolean;
  onRestored: () => void;
  onAdd: () => void;
}) {
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!restoreFocus) return;
    button.current?.focus();
    onRestored();
  }, [restoreFocus, onRestored]);

  return (
    <Button
      ref={button}
      type="button"
      variant="secondary"
      size="sm"
      className="h-11 disabled:text-ink-muted disabled:opacity-100 md:h-9"
      disabled={disabled}
      onClick={onAdd}
    >
      Aggiungi finestra
    </Button>
  );
}

/**
 * One quote section (a room), as the summary of the request (card-recap flow, U3). On top, under
 * "Da completare", the measures the client has to answer (missing, in conflict, a new value from the
 * chat, a photo reading or SYD's estimate), all together under one "Conferma". Below, the summary:
 * what the client said, what the code computed, the element and package choices and the windows,
 * each with where it comes from and its own "Modifica", that opens only that voice. When the card is read again the fields
 * follow the server, except the ones the client touched: what they are typing is never lost.
 */
export function ConfirmationSection({
  section,
  editable,
  saving,
  locked,
  onConfirm,
  editingVoice,
  editingElsewhere,
  restoreVoice,
  onRestored,
  onEdit,
  onCancelEdit,
  headerAction,
}: ConfirmationSectionProps) {
  const hintId = useId();
  const pendingId = useId();
  const measures = section.measures.filter(measurePending);
  const summary = section.measures.filter((m) => !measurePending(m));
  const serverValues = Object.fromEntries(measures.map((m) => [m.name, m.value === null ? '' : String(m.value)]));
  const from = JSON.stringify(serverValues);
  const [stored, setStored] = useState<Fields>(() => ({ from, values: serverValues, touched: new Set() }));
  // New server values: reconciled during render, not in an effect (no frame with stale fields).
  let fields = stored;
  if (stored.from !== from) {
    fields = {
      from,
      values: reconcileDraft(stored.values, stored.touched, serverValues),
      touched: new Set([...stored.touched].filter((name) => name in serverValues)),
    };
    setStored(fields);
  }
  // A field the server just dropped stays dropped.
  const setValue = (name: string, value: string) =>
    setStored((current) =>
      name in current.values
        ? { ...current, values: { ...current.values, [name]: value }, touched: new Set(current.touched).add(name) }
        : current,
    );

  const draft = buildDraft(measures, [], fields.values, {});
  const disabled = !editable || locked;
  const hasPending = measures.length > 0;
  const problem = 'problem' in draft ? PROBLEM_HINT[draft.problem] : null;
  // Not `disabled`: the button keeps the focus while it saves, and its hint is read with it.
  const unavailable = !('update' in draft) || locked || editingElsewhere;
  // One hint at a time: an open voice comes first (the fields cannot be confirmed anyway).
  const hint = editingElsewhere ? OPEN_EDIT_HINT : problem;
  const rowProps = (voice: string) => ({
    canEdit: editable,
    disabled: locked || editingElsewhere,
    restoreFocus: restoreVoice === voice,
    onRestored,
    onEdit: () => onEdit(voice),
  });

  return (
    <div className="space-y-3">
      {section.label !== null && (
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-bold uppercase tracking-widest text-accent-ink">{section.label}</h3>
          {headerAction}
        </div>
      )}
      {hasPending && (
        <div role="group" aria-labelledby={pendingId} className="space-y-3">
          <p id={pendingId} className="text-sm font-semibold text-warning-ink">
            Da completare
          </p>
          {measures.map((measure) => (
            <MeasureField
              key={measureVoice(measure.name)}
              measure={measure}
              value={fields.values[measure.name]}
              disabled={disabled}
              onChange={(value) => setValue(measure.name, value)}
            />
          ))}
          {editable && (
            <>
              {/* Nothing is sent on Enter: only the button confirms. */}
              <Button
                type="button"
                size="sm"
                // Unavailable: a tonal look, not a faded primary that reads as broken.
                className="h-11 aria-disabled:cursor-not-allowed aria-disabled:bg-surface-muted aria-disabled:text-ink-muted aria-disabled:hover:bg-surface-muted md:h-9"
                aria-disabled={unavailable || undefined}
                aria-describedby={hint ? hintId : undefined}
                onClick={() => !unavailable && 'update' in draft && onConfirm(draft.update, null)}
              >
                {saving?.voice === null ? 'Salvo…' : 'Conferma'}
              </Button>
              {hint && (
                <p id={hintId} className="text-xs text-ink-muted">
                  {hint}
                </p>
              )}
            </>
          )}
        </div>
      )}
      {summary.map((measure) => {
        const voice = measureVoice(measure.name);
        return editingVoice === voice ? (
          <MeasureRowEditor
            key={voice}
            voice={measure}
            saving={saving?.voice === voice}
            locked={locked}
            onSave={(update) => onConfirm(update, voice)}
            onCancel={onCancelEdit}
          />
        ) : (
          <ConfirmedRow
            key={voice}
            label={measureName(measure.label)}
            value={measure.value === null ? NO_VALUE_LABEL : formatMeasure(measure.value, splitUnit(measure.label).unit)}
            // "confermata" says nothing more than the row itself: only the other sources are named.
            note={measure.source !== null && measure.source !== 'confirmed' ? SOURCE_LABEL[measure.source] : undefined}
            {...rowProps(voice)}
          />
        );
      })}
      {section.element_choices.map((choice) => {
        const voice = choiceVoice(choice.element);
        const chosen = choice.options.find(({ action }) => action === choice.action)?.label ?? choice.action;
        return editingVoice === voice ? (
          <ChoiceRowEditor
            key={voice}
            voice={choice}
            saving={saving?.voice === voice}
            locked={locked}
            onSave={(update) => onConfirm(update, voice)}
            onCancel={onCancelEdit}
          />
        ) : (
          <ConfirmedRow key={voice} label={choice.label} value={capitalize(chosen)} {...rowProps(voice)} />
        );
      })}
      {section.package_choices.map((choice) => {
        const voice = packageChoiceVoice(choice);
        const chosen = choice.options.find(({ option }) => option === choice.option)?.label ?? choice.option;
        return editingVoice === voice ? (
          <PackageChoiceRowEditor
            key={voice}
            voice={choice}
            saving={saving?.voice === voice}
            locked={locked}
            onSave={(update) => onConfirm(update, voice)}
            onCancel={onCancelEdit}
          />
        ) : (
          <ConfirmedRow
            key={voice}
            label={choice.label}
            value={chosen}
            note={packageChoiceNote(choice)}
            {...rowProps(voice)}
          />
        );
      })}
      {section.windows.map((row, index) => {
        const voice = windowVoice(index);
        const { label, value, note } = windowRowText(row);
        const name = section.windows.length > 1 ? `${label}, riga ${index + 1}` : label;
        return editingVoice === voice ? (
          <WindowRowEditor
            key={voice}
            rows={section.windows}
            index={index}
            label={name}
            saving={saving?.voice === voice}
            locked={locked}
            onSave={(update) => onConfirm(update, voice)}
            onCancel={onCancelEdit}
          />
        ) : (
          <ConfirmedRow key={voice} label={label} editName={name} value={value} note={note} {...rowProps(voice)} />
        );
      })}
      {editingVoice === NEW_WINDOW_VOICE ? (
        <WindowRowEditor
          rows={section.windows}
          index={null}
          label="nuova finestra"
          saving={saving?.voice === NEW_WINDOW_VOICE}
          locked={locked}
          onSave={(update) => onConfirm(update, NEW_WINDOW_VOICE)}
          onCancel={onCancelEdit}
        />
      ) : (
        editable &&
        canAddWindow(section) && (
          <AddWindowButton
            disabled={locked || editingElsewhere}
            // Also after the last row was taken out: its "Modifica" is gone.
            restoreFocus={
              restoreVoice?.startsWith('window:') === true &&
              !section.windows.some((_, index) => windowVoice(index) === restoreVoice)
            }
            onRestored={onRestored}
            onAdd={() => onEdit(NEW_WINDOW_VOICE)}
          />
        )
      )}
    </div>
  );
}
