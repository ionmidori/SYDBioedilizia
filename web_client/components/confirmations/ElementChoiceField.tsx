import type { ElementAction, ElementChoiceState } from '@/types/confirmation';
import { SegmentedField } from './SegmentedField';
import { capitalize } from './text';

interface ElementChoiceFieldProps {
  choice: ElementChoiceState;
  value: ElementAction;
  disabled: boolean;
  onChange: (action: ElementAction) => void;
}

/** What to do with an existing element: one of the actions the library allows. */
export function ElementChoiceField({ choice, value, disabled, onChange }: ElementChoiceFieldProps) {
  return (
    <SegmentedField
      label={choice.label}
      options={choice.options.map(({ action, label }) => ({ value: action, label: capitalize(label) }))}
      value={value}
      disabled={disabled}
      onChange={onChange}
    />
  );
}
