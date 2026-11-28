'use client';

import * as React from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { X } from 'lucide-react';
import { Drawer as DrawerPrimitive } from 'vaul';
import { useMediaQuery } from '@/hooks/use-media-query';
import { M3Transition } from '@/lib/m3-motion';
import { cn } from '@/lib/utils';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
    DialogTrigger,
} from '@/components/ui/dialog';
import {
    Drawer,
    DrawerClose,
    DrawerContent,
    DrawerDescription,
    DrawerFooter,
    DrawerHeader,
    DrawerTitle,
    DrawerTrigger,
} from '@/components/ui/drawer';

/**
 * - `dialog`: a modal dialog on desktop, a drawer with "Chiudi" at the bottom on mobile (forms).
 * - `side-panel`: a NON-modal panel on desktop, beside the chat, that leaves the page usable; on
 *   mobile a drawer with two heights (half and full screen), the title and its X fixed on top
 *   (sheets the client reads while chatting: the room sheet).
 */
export type ResponsiveDrawerKind = 'dialog' | 'side-panel';

interface ResponsiveDrawerProps {
    children: React.ReactNode;
    open?: boolean;
    onOpenChange?: (open: boolean) => void;
    trigger?: React.ReactNode;
    title?: string;
    description?: string;
    className?: string;
    /** Default `dialog`. */
    kind?: ResponsiveDrawerKind;
    /** `side-panel` on desktop: where the panel sits (the caller knows what it stands beside). */
    panelClassName?: string;
}

/** One container, three shapes: picked by the kind and the screen. */
export function ResponsiveDrawer({ kind = 'dialog', panelClassName, ...props }: ResponsiveDrawerProps) {
    const isDesktop = useMediaQuery('(min-width: 768px)');
    if (kind === 'side-panel') {
        return isDesktop ? <SidePanel {...props} placement={panelClassName} /> : <SnapDrawer {...props} />;
    }
    return isDesktop ? <ModalDialog {...props} /> : <FormDrawer {...props} />;
}

type ShapeProps = Omit<ResponsiveDrawerProps, 'kind' | 'panelClassName'>;

function ModalDialog({ children, open, onOpenChange, trigger, title, description, className }: ShapeProps) {
    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            {trigger && <DialogTrigger asChild>{trigger}</DialogTrigger>}
            <DialogContent className={className}>
                <DialogHeader>
                    {title && <DialogTitle>{title}</DialogTitle>}
                    {description && <DialogDescription>{description}</DialogDescription>}
                </DialogHeader>
                {children}
            </DialogContent>
        </Dialog>
    );
}

function FormDrawer({ children, open, onOpenChange, trigger, title, description, className }: ShapeProps) {
    return (
        <Drawer open={open} onOpenChange={onOpenChange}>
            {trigger && <DrawerTrigger asChild>{trigger}</DrawerTrigger>}
            <DrawerContent className={className}>
                <DrawerHeader className="text-left">
                    {title && <DrawerTitle>{title}</DrawerTitle>}
                    {description && <DrawerDescription>{description}</DrawerDescription>}
                </DrawerHeader>
                <div className="px-4 pb-8">
                    {children}
                </div>
                <DrawerFooter className="pt-2">
                    <DrawerClose asChild>
                        <button className="w-full py-3 bg-transparent text-ink-subtle hover:text-ink-muted text-sm font-medium transition-colors">
                            Chiudi
                        </button>
                    </DrawerClose>
                </DrawerFooter>
            </DrawerContent>
        </Drawer>
    );
}

const CLOSE_BUTTON_CLASS = cn(
    'inline-flex size-11 md:size-9 shrink-0 items-center justify-center rounded-full text-ink-muted',
    'transition-colors hover:bg-surface-muted hover:text-ink active:bg-line',
    'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
);

/**
 * Desktop, non-modal: no scrim, no focus trap, a click elsewhere (the chat) does not close it. Esc
 * and the X close it; the focus goes back to whatever opened it (it may be opened from the URL,
 * with no Radix trigger to return to).
 */
function SidePanel({
    children,
    open = false,
    onOpenChange,
    title,
    description,
    className,
    placement,
}: ShapeProps & { placement?: string }) {
    const reduceMotion = useReducedMotion();
    const [opener, setOpener] = React.useState<HTMLElement | null>(null);
    const [wasOpen, setWasOpen] = React.useState(open);
    if (open !== wasOpen) {
        setWasOpen(open);
        // Read during the render that opens it: the opener still has the focus.
        if (open && typeof document !== 'undefined') setOpener(document.activeElement as HTMLElement | null);
    }
    const offset = reduceMotion ? 0 : 24;

    return (
        <DialogPrimitive.Root open={open} onOpenChange={onOpenChange} modal={false}>
            <AnimatePresence>
                {open && (
                    <DialogPrimitive.Portal forceMount>
                        <DialogPrimitive.Content
                            asChild
                            forceMount
                            onInteractOutside={(event) => event.preventDefault()}
                            onCloseAutoFocus={(event) => {
                                event.preventDefault();
                                if (opener?.isConnected) opener.focus();
                            }}
                            {...(description ? {} : { 'aria-describedby': undefined })}
                        >
                            <motion.div
                                initial={{ opacity: 0, x: offset }}
                                animate={{ opacity: 1, x: 0 }}
                                exit={{ opacity: 0, x: offset }}
                                transition={M3Transition.overlayFade}
                                className={cn(
                                    'fixed z-[100] flex flex-col overflow-hidden rounded-3xl border border-line bg-canvas shadow-2',
                                    placement ?? 'right-6 bottom-4 h-[min(850px,calc(100vh-40px))] w-[400px]',
                                    className,
                                )}
                            >
                                <div className="flex shrink-0 items-start gap-2 border-b border-line px-5 py-4">
                                    <div className="min-w-0 flex-1">
                                        {title && (
                                            <DialogPrimitive.Title className="truncate font-serif text-lg font-semibold text-ink">
                                                {title}
                                            </DialogPrimitive.Title>
                                        )}
                                        {description && (
                                            <DialogPrimitive.Description className="text-sm text-ink-muted">
                                                {description}
                                            </DialogPrimitive.Description>
                                        )}
                                    </div>
                                    <DialogPrimitive.Close className={CLOSE_BUTTON_CLASS} aria-label={title ? `Chiudi ${title}` : 'Chiudi'}>
                                        <X aria-hidden="true" className="size-5" />
                                    </DialogPrimitive.Close>
                                </div>
                                <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4">{children}</div>
                            </motion.div>
                        </DialogPrimitive.Content>
                    </DialogPrimitive.Portal>
                )}
            </AnimatePresence>
        </DialogPrimitive.Root>
    );
}

// Half screen, then full screen.
const SNAP_POINTS: (number | string)[] = [0.5, 1];

/**
 * Mobile: a drawer with two heights. The title and the X stay on top while the content scrolls
 * (only at full height: at half height a drag moves the drawer); no "Chiudi" at the bottom, the X
 * and the drag close it. The bottom margin clears the home indicator.
 */
function SnapDrawer({ children, open, onOpenChange, title, description, className }: ShapeProps) {
    const [snap, setSnap] = React.useState<number | string | null>(SNAP_POINTS[0]);
    const [wasOpen, setWasOpen] = React.useState(open);
    if (open !== wasOpen) {
        setWasOpen(open);
        if (open) setSnap(SNAP_POINTS[0]);
    }
    const full = snap === SNAP_POINTS[SNAP_POINTS.length - 1];

    return (
        <DrawerPrimitive.Root
            open={open}
            onOpenChange={onOpenChange}
            snapPoints={SNAP_POINTS}
            activeSnapPoint={snap}
            setActiveSnapPoint={setSnap}
        >
            <DrawerPrimitive.Portal>
                <DrawerPrimitive.Overlay className="fixed inset-0 z-[100] bg-scrim" />
                <DrawerPrimitive.Content
                    {...(description ? {} : { 'aria-describedby': undefined })}
                    className={cn(
                        'fixed inset-x-0 bottom-0 z-[100] flex h-full max-h-[97%] flex-col rounded-t-3xl border border-line bg-canvas shadow-3',
                        'outline-hidden',
                        className,
                    )}
                >
                    <div aria-hidden="true" className="mx-auto mt-3 h-1.5 w-12 shrink-0 rounded-full bg-line-strong" />
                    <div className="flex shrink-0 items-start gap-2 border-b border-line px-4 pb-3 pt-2">
                        <div className="min-w-0 flex-1">
                            {title && (
                                <DrawerPrimitive.Title className="truncate font-serif text-lg font-semibold text-ink">
                                    {title}
                                </DrawerPrimitive.Title>
                            )}
                            {description && (
                                <DrawerPrimitive.Description className="text-sm text-ink-muted">
                                    {description}
                                </DrawerPrimitive.Description>
                            )}
                        </div>
                        <DrawerPrimitive.Close className={CLOSE_BUTTON_CLASS} aria-label={title ? `Chiudi ${title}` : 'Chiudi'}>
                            <X aria-hidden="true" className="size-5" />
                        </DrawerPrimitive.Close>
                    </div>
                    <div
                        className={cn(
                            'min-h-0 flex-1 overscroll-contain px-4 pt-4 pb-[calc(1rem+env(safe-area-inset-bottom))]',
                            full ? 'overflow-y-auto' : 'overflow-hidden',
                        )}
                    >
                        {children}
                    </div>
                </DrawerPrimitive.Content>
            </DrawerPrimitive.Portal>
        </DrawerPrimitive.Root>
    );
}
