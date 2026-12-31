import * as React from 'react';
import { useState, useRef, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogOverlay } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Play, Scissors, X } from 'lucide-react';
import { Slider } from '@/components/ui/slider';
import { triggerHaptic } from '@/lib/haptics';
import {
    MAX_VIDEO_SECONDS,
    firstSelection,
    isKnownDuration,
    moveSelection,
    selectedRange,
    type Selection,
} from '@/lib/chat/video-clip';
import { canCompressVideoInBrowser } from '@/lib/video/compress-video';
import type { VideoRange } from '@/types/media';

/**
 * What the chosen part is for. Where the browser can cut the video before the upload only the part
 * is uploaded, unless this video cannot be converted; elsewhere the whole video always is, and the
 * part is what SYD watches in the chat. The notice says which, so nobody is told that what they cut
 * out stays on the device when it may not.
 */
function partNotice(unreadable: boolean): string {
    const cut = canCompressVideoInBrowser();
    if (unreadable) {
        const watched = `SYD guarderà i primi ${MAX_VIDEO_SECONDS} secondi.`;
        return cut
            ? `Non riusciamo a mostrare l’anteprima: ${watched} Se questo dispositivo non riesce a tagliare il video, lo caricheremo intero tra i file del progetto.`
            : `Non riusciamo a mostrare l’anteprima: nella chat ${watched} Per il preventivo può usare il video intero, che resta tra i file del progetto.`;
    }
    return cut
        ? `Caricheremo solo la parte scelta, al massimo ${MAX_VIDEO_SECONDS} secondi. Se questo dispositivo non riesce a tagliarla, caricheremo il video intero, che resta tra i file del progetto.`
        : `Nella chat SYD guarda solo la parte scelta, al massimo ${MAX_VIDEO_SECONDS} secondi. Per il preventivo può usare il video intero, che resta tra i file del progetto.`;
}

const THUMB_LABELS = ['Inizio della parte da guardare', 'Fine della parte da guardare'] as const;
const SLIDER_STEP_SECONDS = 0.1;
const MIN_SELECTION_STEPS = 10; // one second
/** After this wait the video can be attached without a preview. */
const READ_TIMEOUT_MS = 5_000;

export interface VideoTrimmerProps {
    /** The video file to be trimmed */
    file: File | null;
    /** Open state of the dialog */
    isOpen: boolean;
    /** Triggered when the user confirms. No `range` when the browser cannot read the video. */
    onConfirm: (file: File, range?: VideoRange) => void;
    /** Triggered when the dialog is closed or cancelled */
    onCancel: () => void;
}

export function VideoTrimmer({ file, isOpen, onConfirm, onCancel }: VideoTrimmerProps) {
    const videoRef = useRef<HTMLVideoElement>(null);
    
    // Consolidate state to avoid cascading renders in useEffect
    const [videoState, setVideoState] = useState<{
        url: string | null;
        duration: number;
        isPlaying: boolean;
        range: Selection;
        unreadable: boolean;
    }>({
        url: null,
        duration: 0,
        isPlaying: false,
        range: [0, 0],
        unreadable: false
    });

    /** Without a known duration there is no part to choose; with one, the selection stays valid. */
    const handleUnreadable = () =>
        setVideoState(prev => (prev.duration > 0 ? prev : { ...prev, unreadable: true }));

    useEffect(() => {
        let url: string | null = null;
        if (file && isOpen) {
            url = URL.createObjectURL(file);
            const currentUrl = url;
            const timer = setTimeout(() => {
                setVideoState(prev => ({
                    ...prev,
                    url: currentUrl,
                    duration: 0,
                    isPlaying: false,
                    range: [0, 0],
                    unreadable: false
                }));
            }, 0);
            const giveUp = setTimeout(handleUnreadable, READ_TIMEOUT_MS);
            return () => {
                clearTimeout(timer);
                clearTimeout(giveUp);
                URL.revokeObjectURL(currentUrl);
            };
        } else {
            const timer = setTimeout(() => {
                setVideoState({
                    url: null,
                    duration: 0,
                    isPlaying: false,
                    range: [0, 0],
                    unreadable: false
                });
            }, 0);
            return () => clearTimeout(timer);
        }
    }, [file, isOpen]);

    const handleLoadedMetadata = () => {
        if (videoRef.current) {
            const duration = videoRef.current.duration;
            if (!isKnownDuration(duration)) {
                handleUnreadable();
                return;
            }
            setVideoState(prev => ({ ...prev, duration, range: firstSelection(duration), unreadable: false }));
        }
    };

    const handleTimeUpdate = () => {
        if (videoRef.current) {
            const current = videoRef.current.currentTime;
            
            // Loop back if playing beyond trim end
            if (videoState.isPlaying && current >= videoState.range[1]) {
                videoRef.current.pause();
                setVideoState(prev => ({ ...prev, isPlaying: false }));
                videoRef.current.currentTime = videoState.range[0];
            }
        }
    };

    const togglePlay = () => {
        if (videoRef.current) {
            if (videoState.isPlaying) {
                videoRef.current.pause();
            } else {
                // If at the end of the trim, restart
                if (videoRef.current.currentTime >= videoState.range[1]) {
                    videoRef.current.currentTime = videoState.range[0];
                }
                videoRef.current.play();
            }
            setVideoState(prev => ({ ...prev, isPlaying: !prev.isPlaying }));
            triggerHaptic();
        }
    };

    const handleRangeChange = (value: number[]) => {
        if (value.length === 2 && videoRef.current) {
            const [start, end] = moveSelection(videoState.range, [value[0], value[1]]);
            setVideoState(prev => ({ ...prev, range: [start, end] }));
            
            // Only seek if paused to let user preview the trim
            if (!videoState.isPlaying) {
                 videoRef.current.currentTime = start;
            }
        }
    };

    const handleConfirm = () => {
        if (file) {
            onConfirm(file, selectedRange(videoState.range, videoState.duration));
        }
    };

    // Format time: MM:SS.ms
    const formatTime = (seconds: number) => {
        const m = Math.floor(seconds / 60);
        const s = Math.floor(seconds % 60);
        return `${m}:${s.toString().padStart(2, '0')}`;
    };

    return (
        <Dialog open={isOpen} onOpenChange={(open) => !open && onCancel()}>
            <DialogOverlay className="bg-shade/80 backdrop-blur-sm" />
            {/* The dialog may open over a drawer: dragging the slider must not drag it. */}
            <DialogContent data-vaul-no-drag className="sm:max-w-[425px] p-0 overflow-hidden bg-canvas border-line shadow-2xl">
                <DialogTitle className="sr-only">Ritaglio Video</DialogTitle>
                <DialogDescription className="sr-only">Seleziona la parte di video da inviare.</DialogDescription>

                {/* Header */}
                <div className="flex justify-between items-center p-4 border-b border-line bg-canvas/50">
                    <h2 className="text-lg font-semibold text-accent-ink flex items-center gap-2">
                        <Scissors className="w-5 h-5" /> Ritaglia Video
                    </h2>
                    <Button variant="ghost" size="icon" onClick={onCancel} aria-label="Chiudi ritaglio video" className="text-ink-muted hover:text-on-scrim rounded-full">
                        <X className="w-5 h-5" aria-hidden="true" />
                    </Button>
                </div>

                {/* Video Container */}
                <div className="relative w-full aspect-video bg-shade flex items-center justify-center overflow-hidden">
                    {videoState.url && (
                        <video
                            ref={videoRef}
                            src={videoState.url}
                            className="w-full h-full object-contain"
                            onLoadedMetadata={handleLoadedMetadata}
                            onError={handleUnreadable}
                            onTimeUpdate={handleTimeUpdate}
                            onEnded={() => setVideoState(prev => ({ ...prev, isPlaying: false }))}
                            playsInline
                            preload="metadata"
                        />
                    )}

                    {/* Play/Pause Overlay Button */}
                    <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
                        <AnimatePresence>
                            {!videoState.isPlaying && videoState.duration > 0 && (
                                <motion.div
                                    initial={{ opacity: 0, scale: 0.8 }}
                                    animate={{ opacity: 1, scale: 1 }}
                                    exit={{ opacity: 0, scale: 0.8 }}
                                    className="w-16 h-16 rounded-full bg-primary/80 flex items-center justify-center shadow-[0_0_30px_color-mix(in_oklab,var(--color-primary)_50%,transparent)] backdrop-blur-md pointer-events-auto cursor-pointer"
                                    onClick={togglePlay}
                                >
                                    <Play className="w-8 h-8 text-on-scrim ml-1" />
                                </motion.div>
                            )}
                        </AnimatePresence>
                    </div>
                </div>

                {/* Controls Area (Glassmorphism) */}
                <div className="p-5 flex flex-col gap-6 bg-gradient-to-t from-canvas to-canvas/80">
                    
                    {/* Time display */}
                    <div className="flex justify-between text-xs text-ink-muted font-mono tabular-nums">
                        <span>{formatTime(videoState.range[0])}</span>
                        <span>{formatTime(videoState.range[1])}</span>
                    </div>

                    {/* Range Slider */}
                    {videoState.duration > 0 && (
                        <div className="relative flex items-center h-6">
                           <Slider
                                defaultValue={[0, videoState.duration]}
                                value={videoState.range}
                                min={0}
                                max={videoState.duration}
                                step={SLIDER_STEP_SECONDS}
                                minStepsBetweenThumbs={MIN_SELECTION_STEPS}
                                thumbLabels={THUMB_LABELS}
                                onValueChange={handleRangeChange}
                                className="z-10"
                            />
                        </div>
                    )}

                    <p className="text-sm text-ink-muted">{partNotice(videoState.unreadable)}</p>

                    {/* Action Buttons */}
                    <div className="flex justify-between items-center mt-2">
                         <div className="text-sm text-ink-muted tabular-nums">
                            Durata: {formatTime(videoState.range[1] - videoState.range[0])}
                         </div>
                        <div className="flex gap-3">
                            <Button variant="ghost" onClick={onCancel} className="text-ink hover:bg-on-scrim/5 rounded-xl">
                                Annulla
                            </Button>
                            <Button
                                onClick={handleConfirm}
                                disabled={!videoState.unreadable && videoState.duration === 0}
                                className="bg-primary hover:bg-primary-hover text-on-primary rounded-xl shadow-lg"
                            >
                                Allega video
                            </Button>
                        </div>
                    </div>
                </div>
            </DialogContent>
        </Dialog>
    );
}
