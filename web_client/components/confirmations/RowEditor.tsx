import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import type {
  ConfirmationUpdate,
  ElementAction,
  ElementChoiceState,
  MeasureState,
  PackageChoiceState,
  WindowRow,
  WindowState,
} from '@/types/confirmation';
import {
  PROBLEM_HINT,
  WINDOW_HINT,
  type WindowText,
  buildDraft,
  packageChoiceUpdate,
  parseWindow,
  windowsUpdate,
} from './draft';
import { ElementChoiceField } from './ElementChoiceField';
import { MeasureField } from './MeasureField';
import { PackageChoiceField } from './PackageChoiceField';
import { measureName } from './text';
import { WindowsField } from './WindowsField';

interface EditorFrameProps {
  children: ReactNode;
  /** The voice being changed: names the group, so two "Conferma" can be told apart. */
  label: string;
  canSave: boolean;
  saving: boolean;
  /** A confirmation is in flight. */
  locked: boolean;
  hint?: string;
  onSave: () => void;
  onCancel: () => void;
  /** A further action of the voice, after Conferma and Annulla. */
  extra?: ReactNode;
}

/** The field being changed with its own Conferma and Annulla. Nothing is sent on Enter: only the button saves. */
function EditorFrame({ children, label, canSave, saving, locked, hint, onSave, onCancel, extra }: EditorFrameProps) {
  const frame = useRef<HTMLDivElement>(null);
  const hintId = useId();
  // Not `disabled`: the button keeps the focus while it saves, and its hint is read with it.
  const unavailable = !canSave || locked;
  // Opened by the client: the focus goes to the field (the chosen action for a choice).
  useEffect(() => {
    const root = frame.current;
    (root?.querySelector<HTMLInputElement>('input:checked') ?? root?.querySelector<HTMLInputElement>('input'))?.focus();
  }, []);

  return (
    <div
      ref={frame}
      role="group"
      aria-label={`Modifica ${label}`}
      className="space-y-2 rounded-xl border border-line bg-surface p-3"
    >
      {children}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          size="sm"
          className="h-11 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 aria-disabled:hover:bg-primary md:h-9"
          aria-disabled={unavailable || undefined}
          aria-describedby={hint ? hintId : undefined}
          onClick={() => !unavailable && onSave()}
        >
          {saving ? 'Salvo…' : 'Conferma'}
        </Button>
        <Button type="button" variant="ghost" size="sm" className="h-11 md:h-9" disabled={locked} onClick={onCancel}>
          Annulla
        </Button>
        {extra}
      </div>
      {hint && (
        <p id={hintId} className="text-xs text-ink-muted">
          {hint}
        </p>
      )}
    </div>
  );
}

interface RowEditorProps<T> {
  voice: T;
  saving: boolean;
  locked: boolean;
  onSave: (update: ConfirmationUpdate) => void;
  onCancel: () => void;
}

/** Changes one confirmed measure: only that measure goes to the backend. */
export function MeasureRowEditor({ voice: measure, saving, locked, onSave, onCancel }: RowEditorProps<MeasureState>) {
  const [value, setValue] = useState(measure.value === null ? '' : String(measure.value));
  const draft = buildDraft([measure], [], { [measure.name]: value }, {});

  return (
    <EditorFrame
      label={measureName(measure.label)}
      canSave={'update' in draft}
      saving={saving}
      locked={locked}
      hint={'problem' in draft ? PROBLEM_HINT[draft.problem] : undefined}
      onSave={() => 'update' in draft && onSave(draft.update)}
      onCancel={onCancel}
    >
      <MeasureField measure={measure} value={value} disabled={locked} onChange={setValue} />
    </EditorFrame>
  );
}

/** Changes one confirmed element choice: only that choice goes to the backend. */
export function ChoiceRowEditor({ voice: choice, saving, locked, onSave, onCancel }: RowEditorProps<ElementChoiceState>) {
  const [action, setAction] = useState<ElementAction>(choice.action);
  const draft = buildDraft([], [choice], {}, { [choice.element]: action });

  return (
    <EditorFrame
      label={choice.label}
      canSave={'update' in draft}
      saving={saving}
      locked={locked}
      onSave={() => 'update' in draft && onSave(draft.update)}
      onCancel={onCancel}
    >
      <ElementChoiceField choice={choice} value={action} disabled={locked} onChange={setAction} />
    </EditorFrame>
  );
}

/** Changes one option of a package: only that choice goes to the backend. */
export function PackageChoiceRowEditor({ voice: choice, saving, locked, onSave, onCancel }: RowEditorProps<PackageChoiceState>) {
  const [option, setOption] = useState(choice.option);

  return (
    <EditorFrame
      label={choice.label}
      canSave
      saving={saving}
      locked={locked}
      onSave={() => onSave(packageChoiceUpdate(choice, option))}
      onCancel={onCancel}
    >
      <PackageChoiceField choice={choice} value={option} disabled={locked} onChange={setOption} />
    </EditorFrame>
  );
}

/** What a new row starts from: one window, the rest still to say. */
const NEW_WINDOW: WindowText = { kind: 'finestra', count: '1', width: '', height: '', opening: null };

// Never rounded: a side sent back as it came stays the chat's or the photo's.
const sideText = (side: number | null) => (side === null ? '' : String(side).replace('.', ','));

const windowText = ({ kind, count, width_m, height_m, opening }: WindowState): WindowText => ({
  kind,
  count: String(count),
  width: sideText(width_m),
  height: sideText(height_m),
  opening,
});

const windowRow = ({ kind, count, width_m, height_m, opening }: WindowState): WindowRow => ({
  kind,
  count,
  width_m,
  height_m,
  opening,
});

interface WindowRowEditorProps {
  /** Every row of the section: they are all saved together. */
  rows: readonly WindowState[];
  /** The row being changed; `null`: a new one. */
  index: number | null;
  /** The row as the summary names it. */
  label: string;
  saving: boolean;
  locked: boolean;
  onSave: (update: ConfirmationUpdate) => void;
  onCancel: () => void;
}

/** Changes, adds or takes out one row of windows. A section always keeps at least one. */
export function WindowRowEditor({ rows, index, label, saving, locked, onSave, onCancel }: WindowRowEditorProps) {
  const [text, setText] = useState<WindowText>(() => (index === null ? NEW_WINDOW : windowText(rows[index])));
  const parsed = parseWindow(text);

  // The rows on screen: what is saved starts from them, and the backend checks they are still today's.
  const shown = rows.map(windowRow);
  const save = () => {
    if (!('row' in parsed)) return;
    const next = index === null ? [...shown, parsed.row] : shown.map((row, i) => (i === index ? parsed.row : row));
    onSave(windowsUpdate(next, shown));
  };
  const remove = () => onSave(windowsUpdate(shown.filter((_, i) => i !== index), shown));

  return (
    <EditorFrame
      label={label}
      canSave={'row' in parsed}
      saving={saving}
      locked={locked}
      hint={'problem' in parsed ? WINDOW_HINT[parsed.problem] : undefined}
      onSave={save}
      onCancel={onCancel}
      extra={
        index !== null &&
        rows.length > 1 && (
          <Button type="button" variant="ghost" size="sm" className="h-11 md:h-9" disabled={locked} onClick={remove}>
            Togli questa riga
          </Button>
        )
      }
    >
      <WindowsField value={text} disabled={locked} onChange={setText} />
    </EditorFrame>
  );
}
