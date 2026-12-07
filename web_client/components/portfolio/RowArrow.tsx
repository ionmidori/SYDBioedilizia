import { ChevronLeft, ChevronRight } from 'lucide-react';

/** Previous/next button of the desktop gallery row. */
export function RowArrow({
    direction,
    disabled,
    onClick,
}: {
    direction: 'prev' | 'next';
    disabled: boolean;
    onClick: () => void;
}) {
    const Icon = direction === 'prev' ? ChevronLeft : ChevronRight;

    return (
        <button
            type="button"
            onClick={onClick}
            disabled={disabled}
            aria-label={direction === 'prev' ? 'Progetti precedenti' : 'Progetti successivi'}
            className="flex h-11 w-11 items-center justify-center rounded-none border border-line bg-canvas text-ink transition-colors duration-200 [@media(hover:hover)]:hover:border-ink [@media(hover:hover)]:hover:text-primary-ink focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas disabled:border-line disabled:text-ink-subtle disabled:pointer-events-none cursor-pointer"
        >
            <Icon className="w-5 h-5" strokeWidth={1.5} aria-hidden="true" />
        </button>
    );
}
