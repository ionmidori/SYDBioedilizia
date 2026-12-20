'use client';

import * as React from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { AnimatePresence, motion, useDragControls, useReducedMotion, type PanInfo } from 'framer-motion';
import { X } from 'lucide-react';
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
    /**
     * `side-panel` on mobile: px kept free at the bottom at half height (the chat composer, so the
     * client can still write); at full height the sheet covers it.
     */
    bottomInset?: number;
}

/** One container, three shapes: picked by the kind and the screen. */
export function ResponsiveDrawer({ kind = 'dialog', panelClassName, bottomInset = 0, ...props }: ResponsiveDrawerProps) {
    const isDesktop = useMediaQuery('(min-width: 768px)');
    if (kind === 'side-panel') {
        return isDesktop ? <SidePanel {...props} placement={panelClassName} /> : <MobileSheet {...props} bottomInset={bottomInset} />;
    }
    return isDesktop ? <ModalDialog {...props} /> : <FormDrawer {...props} />;
}

type ShapeProps = Omit<ResponsiveDrawerProps, 'kind' | 'panelClassName' | 'bottomInset'>;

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
                <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-4">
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
 * The last child of a scrolling body: sticks to its bottom edge and fades what scrolls under it, so
 * a cut row reads as "more below". At the end of the scroll it sits in the bottom padding.
 */
function ScrollFade({ className }: { className: string }) {
    return (
        <div
            data-testid="scroll-fade"
            aria-hidden="true"
            className={cn('pointer-events-none sticky bottom-0 h-6 bg-linear-to-t from-canvas', className)}
        />
    );
}

/**
 * Non-modal shapes have no Radix trigger to return to (they may open from the URL): the element
 * that had the focus when the shape opened gets it back on close. Read during the render that
 * opens it, while the opener still has the focus.
 */
function useOpenerFocus(open: boolean) {
    const [opener, setOpener] = React.useState<HTMLElement | null>(null);
    const [wasOpen, setWasOpen] = React.useState(open);
    if (open !== wasOpen) {
        setWasOpen(open);
        if (open && typeof document !== 'undefined') setOpener(document.activeElement as HTMLElement | null);
    }
    return (event: Event) => {
        event.preventDefault();
        if (opener?.isConnected) opener.focus();
    };
}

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
    const restoreFocus = useOpenerFocus(open);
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
                            onCloseAutoFocus={restoreFocus}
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
                                <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4">
                                    {children}
                                    <ScrollFade className="-mx-5 -mb-4" />
                                </div>
                            </motion.div>
                        </DialogPrimitive.Content>
                    </DialogPrimitive.Portal>
                )}
            </AnimatePresence>
        </DialogPrimitive.Root>
    );
}

const DRAG_THRESHOLD = 60;

/**
 * Mobile, non-modal (decision E2): a sheet from the bottom with two heights, half and full screen.
 * At half height the chat stays readable and usable (the sheet rests above its composer,
 * `bottomInset`): no scrim, no focus trap, a tap elsewhere
 * does not close it. Not vaul: its `modal={false}` still leaves the Radix dialog modal (the page is
 * hidden from screen readers and the focus is pulled back into the drawer).
 * The handle switches height on tap or drag (drag down at half height closes); the title and the X
 * stay on top while the body scrolls, at both heights; Esc and the X close it, the focus goes back
 * to the opener. The bottom margin clears the home indicator.
 */
function MobileSheet({
    children,
    open = false,
    onOpenChange,
    title,
    description,
    className,
    bottomInset,
}: ShapeProps & { bottomInset: number }) {
    const reduceMotion = useReducedMotion();
    const restoreFocus = useOpenerFocus(open);
    const dragControls = useDragControls();
    const dragged = React.useRef(false);
    const [full, setFull] = React.useState(false);
    const [wasOpen, setWasOpen] = React.useState(open);
    if (open !== wasOpen) {
        setWasOpen(open);
        if (open) setFull(false);
    }
    const startDrag = (event: React.PointerEvent) => dragControls.start(event);
    const onDragEnd = (_: unknown, info: PanInfo) => {
        // The click that ends a drag is not a tap on the handle.
        requestAnimationFrame(() => {
            dragged.current = false;
        });
        if (info.offset.y < -DRAG_THRESHOLD) setFull(true);
        else if (info.offset.y > DRAG_THRESHOLD) {
            if (full) setFull(false);
            else onOpenChange?.(false);
        }
    };
    const offscreen = reduceMotion ? { opacity: 0 } : { y: '100%' };

    return (
        <DialogPrimitive.Root open={open} onOpenChange={onOpenChange} modal={false}>
            <AnimatePresence>
                {open && (
                    <DialogPrimitive.Portal forceMount>
                        <DialogPrimitive.Content
                            asChild
                            forceMount
                            onInteractOutside={(event) => event.preventDefault()}
                            onCloseAutoFocus={restoreFocus}
                            {...(description ? {} : { 'aria-describedby': undefined })}
                        >
                            <motion.div
                                initial={offscreen}
                                animate={{ y: 0, opacity: 1 }}
                                exit={offscreen}
                                transition={M3Transition.containerTransform}
                                drag="y"
                                dragListener={false}
                                dragControls={dragControls}
                                dragConstraints={{ top: 0, bottom: 0 }}
                                dragElastic={0.3}
                                onDragStart={() => {
                                    dragged.current = true;
                                }}
                                onDragEnd={onDragEnd}
                                className={cn(
                                    'fixed inset-x-0 bottom-0 z-[110] flex flex-col rounded-t-3xl border-t border-x border-line bg-canvas shadow-3 outline-hidden',
                                    'transition-[height] duration-300 ease-out motion-reduce:transition-none',
                                    full ? 'h-[97dvh]' : 'h-[50dvh]',
                                    className,
                                )}
                                style={{ bottom: full ? 0 : bottomInset }}
                            >
                                <button
                                    type="button"
                                    aria-expanded={full}
                                    aria-label={full ? 'Metà schermo' : 'Schermo intero'}
                                    onPointerDown={startDrag}
                                    onClick={() => {
                                        if (!dragged.current) setFull((current) => !current);
                                    }}
                                    className={cn(
                                        'mx-auto -mb-2 flex h-11 w-24 shrink-0 touch-none items-center justify-center rounded-full',
                                        'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                                    )}
                                >
                                    <span aria-hidden="true" className="h-1.5 w-12 rounded-full bg-line-strong" />
                                </button>
                                <div
                                    onPointerDown={startDrag}
                                    className="flex shrink-0 touch-none items-start gap-2 border-b border-line px-4 pb-3"
                                >
                                    <div className="min-w-0 flex-1 pt-2">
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
                                <div
                                    data-testid="snap-drawer-body"
                                    className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pt-4 pb-[calc(2rem+env(safe-area-inset-bottom))]"
                                >
                                    {children}
                                    <ScrollFade className="-mx-4 -mb-[calc(2rem+env(safe-area-inset-bottom))]" />
                                </div>
                            </motion.div>
                        </DialogPrimitive.Content>
                    </DialogPrimitive.Portal>
                )}
            </AnimatePresence>
        </DialogPrimitive.Root>
    );
}
