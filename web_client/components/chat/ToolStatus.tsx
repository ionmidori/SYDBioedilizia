import React from 'react';
import { ImagePreview } from '@/components/chat/ImagePreview';
import { GalleryCard } from '@/components/chat/GalleryCard';
import { AiImageLabel } from '@/components/ui/ai-image-label';
import { RenderScopeNote } from '@/components/ui/render-scope-note';

interface ToolInvocation {
    toolCallId: string;
    toolName: string;
    state: 'call' | 'result';
    args?: unknown;
    result?: unknown;
}

/**
 * A render that failed, shown to the user. Other tools' errors are messages
 * for the agent, which answers in text (e.g. select_room refused to a guest):
 * shown, they read as a failed image.
 */
export function isRenderError(toolName: string, result: unknown): boolean {
    const typed = result as { error?: unknown; status?: unknown } | null | undefined;
    return toolName === 'generate_render' && (!!typed?.error || typed?.status === 'error');
}

interface ToolStatusProps {
    tool: ToolInvocation;
    onImageClick: (imageUrl: string) => void;
}

/**
 * Tool invocation status component
 * Displays loading states, results, and errors for AI tool calls
 * ✅ Memoized to prevent unnecessary re-renders
 */
export const ToolStatus = React.memo<ToolStatusProps>(({ tool, onImageClick }) => {
    // Loading state: Tool is being called
    if (tool.state === 'call') {
        if (tool.toolName === 'generate_render') {
            return (
                <div className="flex items-center gap-2 text-sm text-accent-ink italic mt-2">
                    <span className="animate-pulse">🎨</span>
                    Generando rendering...
                </div>
            );
        }

        if (tool.toolName === 'processing_request') {
            return (
                <div className="flex items-center gap-3 p-3 mt-2 rounded-lg bg-accent-subtle border border-line animate-pulse">
                    <span className="text-xl">🧠</span>
                    <span className="text-sm font-medium text-accent-ink">
                        Sto analizzando la richiesta...
                    </span>
                </div>
            );
        }

        if (tool.toolName === 'analyze_room') {
            return (
                <div className="flex flex-col gap-1 mt-2 p-3 bg-accent-subtle border border-line rounded-lg">
                    <div className="flex items-center gap-2 text-sm text-accent-ink font-medium">
                        <span className="animate-pulse text-lg">🧠</span>
                        Agentic Vision in corso...
                    </div>
                    <div className="text-xs text-accent-ink pl-7">
                        <span className="animate-pulse">⚡</span> Analisi parametri strutturali
                    </div>
                </div>
            );
        }

        // Fallback for any other tool
        return (
            <div className="flex items-center gap-2 text-sm text-accent-ink italic mt-2 relative overflow-hidden rounded-md px-2 py-1">
                <div className="absolute inset-0 animate-shimmer opacity-20 pointer-events-none" />
                <span className="animate-pulse">⚙️</span>
                Elaborazione in corso...
            </div>
        );
    }

    // Completed state: Tool finished with result
    if (tool.state === 'result') {
        const result = tool.result || (tool as { output?: unknown }).output;


        // Gallery: Project images
        if (tool.toolName === 'show_project_gallery') {
            try {
                const galleryData = typeof result === 'string' ? JSON.parse(result) : result;
                if (galleryData?.type === 'gallery' && galleryData?.items) {
                    return (
                        <div className="mt-3">
                            <GalleryCard
                                items={galleryData.items}
                                projectId={galleryData.projectId}
                            />
                        </div>
                    );
                }
            } catch (e) {
                console.error('[ToolStatus] Failed to parse gallery data:', e);
                // Fall through to text rendering
            }
        }

        // Success: Image generated
        let parsedResult: unknown = result;
        if (typeof result === 'string') {
            try {
                parsedResult = JSON.parse(result);
            } catch {
                // Ignore
            }
        }
        
        const typedResult = parsedResult as { imageUrl?: string; description?: string; error?: string; status?: string };
        if (typedResult?.imageUrl) {
            return (
                <div className="mt-3">
                    <ImagePreview
                        src={typedResult.imageUrl}
                        alt={typedResult.description || 'Rendering generato'}
                        onClick={onImageClick}
                        className="w-full"
                        badge={<AiImageLabel />}
                    />
                    <RenderScopeNote className="mt-1.5 text-ink-muted" />
                </div>
            );
        }

        // Error: the render failed
        if (isRenderError(tool.toolName, typedResult)) {
            return (
                <div className="mt-3 p-3 bg-danger-subtle border border-danger/20 rounded-lg text-danger-ink text-sm">
                    <p className="font-medium">Errore generazione immagine:</p>
                    <p>{typedResult?.error || 'Si è verificato un errore sconosciuto.'}</p>
                </div>
            );
        }

    }

    return null;
});

ToolStatus.displayName = 'ToolStatus';
