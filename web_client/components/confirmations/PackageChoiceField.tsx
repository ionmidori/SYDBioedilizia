import type { PackageChoiceState } from '@/types/confirmation';
import { SegmentedField } from './SegmentedField';

interface PackageChoiceFieldProps {
  choice: PackageChoiceState;
  value: string;
  disabled: boolean;
  onChange: (option: string) => void;
}

/** An option of a package: one of those the library offers, in a column (they can be long). */
export function PackageChoiceField({ choice, value, disabled, onChange }: PackageChoiceFieldProps) {
  return (
    <SegmentedField
      stacked
      label={choice.label}
      options={choice.options.map(({ option, label }) => ({ value: option, label }))}
      value={value}
      disabled={disabled}
      onChange={onChange}
    />
  );
}
