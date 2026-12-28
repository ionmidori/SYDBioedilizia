import { useId } from "react";
import { MEASURE_MAX, type MeasureState } from "@/types/confirmation";
import {
  NO_VALUE_LABEL,
  SOURCE_LABEL,
  formatNumber,
  measureName,
  splitUnit,
} from "./text";

/** A short number field of the card: touch height, no spinner arrows. */
export const INPUT_CLASS =
  "h-11 w-28 rounded-lg border border-line-strong bg-surface px-2.5 text-right text-base tabular-nums text-ink [appearance:textfield] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring disabled:bg-surface-muted disabled:text-ink-muted md:h-9 md:text-sm [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none";

interface MeasureFieldProps {
  measure: MeasureState;
  /** What the input holds (text: the client may be typing). */
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}

/** One measure of a section: the value to confirm, where it comes from, quick picks for other values. */
export function MeasureField({
  measure,
  value,
  disabled,
  onChange,
}: MeasureFieldProps) {
  const inputId = useId();
  const noteId = `${inputId}-note`;
  const unitId = `${inputId}-unit`;
  const { unit } = splitUnit(measure.label);
  const { proposed, candidates } = measure;
  // The values the chat gave besides the one in the input: one tap to take them.
  const picks = [
    ...new Set([...(proposed === null ? [] : [proposed]), ...candidates]),
  ].filter((pick) => String(pick) !== value);

  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <label
          htmlFor={inputId}
          className="min-w-0 text-sm font-medium text-ink"
        >
          {measureName(measure.label)}
        </label>
        <span className="flex items-center gap-1.5">
          <input
            id={inputId}
            type="number"
            inputMode="decimal"
            step="any"
            min={0}
            max={MEASURE_MAX}
            aria-describedby={unit ? `${unitId} ${noteId}` : noteId}
            value={value}
            disabled={disabled}
            onChange={(event) => onChange(event.target.value)}
            // Touch height; no spinner arrows (typing is faster than clicking 0.1 steps).
            className={INPUT_CLASS}
          />
          {unit && (
            <span id={unitId} className="text-sm text-ink-muted">
              {unit}
            </span>
          )}
        </span>
      </div>
      <p id={noteId} className="text-xs text-ink-muted">
        {measure.source === null
          ? NO_VALUE_LABEL
          : SOURCE_LABEL[measure.source]}
        {proposed !== null && (
          <span className="block text-warning-ink">
            Nuova indicazione dalla chat: {formatNumber(proposed)}
          </span>
        )}
      </p>
      {!disabled && picks.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {picks.map((pick) => (
            <button
              key={pick}
              type="button"
              onClick={() => onChange(String(pick))}
              className="min-h-11 cursor-pointer rounded-lg md:min-h-9 border border-line bg-surface px-3 text-xs font-medium text-primary-ink transition-colors hover:bg-surface-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
            >
              Usa {formatNumber(pick)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
