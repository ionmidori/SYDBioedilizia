import { useId } from 'react';

interface SegmentedFieldProps<T extends string> {
  label: string;
  options: readonly { value: T; label: string }[];
  /** `null`: nothing chosen yet. */
  value: T | null;
  disabled: boolean;
  onChange: (value: T) => void;
  /** Options in a column under the name, each as wide as the field: for long or many labels. */
  stacked?: boolean;
}

/** One of a few options, as a segmented control of radios. */
export function SegmentedField<T extends string>({
  label,
  options,
  value,
  disabled,
  onChange,
  stacked = false,
}: SegmentedFieldProps<T>) {
  const groupId = useId();

  return (
    <div className={stacked ? 'flex flex-col gap-1.5' : 'flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5'}>
      <span id={`${groupId}-label`} className="min-w-0 text-sm font-medium text-ink">
        {label}
      </span>
      <div
        role="radiogroup"
        aria-labelledby={`${groupId}-label`}
        className={`${stacked ? 'flex flex-col' : 'inline-flex'} rounded-xl border border-line-strong bg-surface p-0.5`}
      >
        {options.map((option) => (
          <label key={option.value} className="relative cursor-pointer">
            <input
              type="radio"
              name={groupId}
              value={option.value}
              checked={value === option.value}
              disabled={disabled}
              onChange={() => onChange(option.value)}
              className="peer sr-only"
            />
            <span className="block min-h-11 rounded-[10px] px-3 py-3 md:min-h-9 md:py-2 text-xs font-medium text-ink-muted transition-colors peer-checked:bg-primary peer-checked:text-on-primary peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-disabled:opacity-60">
              {option.label}
            </span>
          </label>
        ))}
      </div>
    </div>
  );
}
