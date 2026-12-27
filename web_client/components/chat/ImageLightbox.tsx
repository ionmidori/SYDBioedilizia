import React from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { AiImageLabel } from '@/components/ui/ai-image-label';
import { RenderScopeNote } from '@/components/ui/render-scope-note';
import { Button } from '@/components/ui/button';
import { isRenderUrl } from '@/lib/security/media-sources';
import { X, Send, Share2 } from 'lucide-react';  // Added Share2
import { useParallax } from '@/hooks/useParallax';  // 🎮 Gyroscope
import { useWebShare } from '@/hooks/useWebShare';  // 📤 Native Share

interface ImageLightboxProps {
    imageUrl: string | null;
    onClose: () => void;
}

/**
 * Image lightbox modal for fullscreen image preview.
 * Now includes:
 * - 🎮 Gyroscope parallax effect (subtle holographic tilt)
 * - 📤 Native Web Share API
 */
import { TransformWrapper, TransformComponent } from "react-zoom-pan-pinch";

// ... imports remain the same

export function ImageLightbox({ imageUrl, onClose }: ImageLightboxProps) {
    // 🎮 Parallax effect (enabled only when lightbox is open)
    const { getTransform, isSupported: parallaxSupported } = useParallax(!!imageUrl);

    // 📤 Web Share API
    const { canShare, shareRender } = useWebShare();

    const handleShare = async () => {
        if (imageUrl) {
            await shareRender(imageUrl, 'Rendering');
        }
    };
    return (
        <AnimatePresence>
            {imageUrl && (
                <motion.div
                    initial={{ opacity: 0 }}
                    animate={{ opacity: 1 }}
                    exit={{ opacity: 0 }}
                    onClick={onClose}
                    role="dialog"
                    aria-label="Anteprima immagine"
                    className="fixed inset-0 z-[120] bg-shade/95 backdrop-blur-md flex items-center justify-center p-4"
                >
                    <div
                        className="relative flex h-full w-full flex-col"
                        onClick={e => e.stopPropagation()}
                    >
                        <div className="relative min-h-0 flex-1">
                            {/* 🔍 Pinch to Zoom Wrapper */}

                            <TransformWrapper
                                initialScale={1}
                                minScale={1}
                                maxScale={4}
                                centerOnInit
                                limitToBounds={true}
                            >
                                <TransformComponent
                                    wrapperStyle={{ width: "100%", height: "100%", position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center" }}
                                    contentStyle={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}
                                >
                                    <motion.img
                                        initial={{ scale: 0.9, opacity: 0 }}
                                        animate={{ scale: 1, opacity: 1 }}
                                        src={imageUrl}
                                        alt="Full preview"
                                        className="max-w-[95vw] max-h-[min(75vh,100%)] object-contain rounded-2xl shadow-2xl border border-on-scrim/10"
                                        style={parallaxSupported ? getTransform(15) : {}}  // 🎮 Apply parallax
                                    />
                                </TransformComponent>
                            </TransformWrapper>
                        </div>

                        {isRenderUrl(imageUrl) && (
                            <AiImageLabel className="absolute left-1/2 top-4 z-[130] -translate-x-1/2" />
                        )}

                        <div className="relative z-[130] flex shrink-0 flex-col items-center gap-3 pb-4">
                            {isRenderUrl(imageUrl) && <RenderScopeNote className="max-w-md text-center text-on-scrim" />}
                            <div className="flex gap-4">
                                <Button
                                    onClick={onClose}
                                    variant="secondary"
                                    aria-label="Chiudi anteprima"
                                    className="border-on-scrim/20 text-on-scrim hover:bg-on-scrim/10"
                                >
                                    <X className="w-4 h-4 mr-2" />
                                    Chiudi
                                </Button>

                                {/* 📤 Native Share Button (if supported) */}
                                {canShare && (
                                    <Button
                                        onClick={handleShare}
                                        variant="secondary"
                                        aria-label="Condividi rendering"
                                        className="border-on-scrim/20 text-on-scrim hover:bg-on-scrim/10"
                                    >
                                        <Share2 className="w-4 h-4 mr-2" />
                                        Condividi
                                    </Button>
                                )}

                                <a
                                    href={imageUrl}
                                    download="renovation-ai-vision.png"
                                    aria-label="Scarica immagine"
                                    className="inline-flex items-center justify-center whitespace-nowrap rounded-md text-sm font-medium ring-offset-canvas transition-colors bg-info text-on-scrim hover:bg-info h-10 px-4 py-2"
                                >
                                    <Send className="w-4 h-4 mr-2 rotate-180" />
                                    Scarica HD
                                </a>
                            </div>
                        </div>
                    </div>
                </motion.div>
            )}
        </AnimatePresence>
    );
}
