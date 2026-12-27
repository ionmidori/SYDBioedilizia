import { cn } from '@/lib/utils';

/** What the quote covers, next to an enlarged render or a reply that shows one. Never on photos or thumbnails. */
export function RenderScopeNote({ className }: { className?: string }) {
    return (
        // A span: in a reply it sits inside the markdown paragraph.
        <span className={cn('block text-xs leading-snug', className)}>
            Arredi ed elettrodomestici mostrati a scopo illustrativo: il preventivo copre esclusivamente le opere edili e impiantistiche.
        </span>
    );
}
