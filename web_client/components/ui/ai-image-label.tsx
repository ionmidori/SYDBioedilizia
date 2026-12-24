import { cn } from '@/lib/utils';

/** Says that an image is a render, wherever the client sees it. Never on the client's photos. */
export function AiImageLabel({ className }: { className?: string }) {
    return (
        <span
            className={cn(
                'pointer-events-none inline-block w-fit rounded-full bg-shade/80 px-2 py-1 text-[11px] font-medium leading-tight text-on-scrim',
                className,
            )}
        >
            Immagine generata con IA
        </span>
    );
}
