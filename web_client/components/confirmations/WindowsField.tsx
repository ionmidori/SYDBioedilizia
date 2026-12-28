import { useId } from 'react';
import { windowKindSchema, windowOpeningSchema } from '@/types/confirmation';
import type { WindowText } from './draft';
import { INPUT_CLASS } from './MeasureField';
import { SegmentedField } from './SegmentedField';
import { WINDOW_KIND_LABEL, WINDOW_OPENING_LABEL, capitalize } from './text';

const KINDS = windowKindSchema.options.map((value) => ({ value, label: WINDOW_KIND_LABEL[value] }));
const OPENINGS = windowOpeningSchema.options.map((value) => ({
  value,
  label: capitalize(WINDOW_OPENING_LABEL[value]),
}));

interface TextInputProps {
  label: string;
  value: string;
  disabled: boolean;
  /** `decimal` accepts the comma the client types (a number input may refuse it). */
  inputMode: 'numeric' | 'decimal';
  unit?: string;
  onChange: (value: string) => void;
}

function TextInput({ label, value, disabled, inputMode, unit, onChange }: TextInputProps) {
  const inputId = useId();
  const unitId = `${inputId}-unit`;

  return (
    <div className="flex items-center justify-between gap-3">
      <label htmlFor={inputId} className="min-w-0 text-sm font-medium text-ink">
        {label}
      </label>
      <span className="flex items-center gap-1.5">
        <input
          id={inputId}
          type="text"
          inputMode={inputMode}
          autoComplete="off"
          aria-describedby={unit ? unitId : undefined}
          value={value}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
          className={INPUT_CLASS}
        />
        {/* The unit keeps its width in every row, so the inputs line up. */}
        <span id={unitId} className="w-4 text-sm text-ink-muted">
          {unit}
        </span>
      </span>
    </div>
  );
}

interface WindowsFieldProps {
  value: WindowText;
  disabled: boolean;
  onChange: (value: WindowText) => void;
}

/** One row of windows: what they are, how many, how large and how they open. */
export function WindowsField({ value, disabled, onChange }: WindowsFieldProps) {
  const set = (patch: Partial<WindowText>) => onChange({ ...value, ...patch });

  return (
    <div className="space-y-2">
      <SegmentedField label="Tipo" options={KINDS} value={value.kind} disabled={disabled} onChange={(kind) => set({ kind })} />
      <TextInput label="Quante" inputMode="numeric" value={value.count} disabled={disabled} onChange={(count) => set({ count })} />
      <TextInput label="Larghezza" unit="m" inputMode="decimal" value={value.width} disabled={disabled} onChange={(width) => set({ width })} />
      <TextInput label="Altezza" unit="m" inputMode="decimal" value={value.height} disabled={disabled} onChange={(height) => set({ height })} />
      <SegmentedField
        label="Apertura"
        options={OPENINGS}
        value={value.opening}
        disabled={disabled}
        onChange={(opening) => set({ opening })}
      />
    </div>
  );
}
