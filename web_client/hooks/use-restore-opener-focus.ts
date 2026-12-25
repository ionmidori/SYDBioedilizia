import { useEffect, useLayoutEffect, useRef } from 'react';

/**
 * Controlled Radix Dialog without <DialogTrigger> leaves Radix's internal triggerRef null, so the
 * opener is captured before FocusScope moves focus in and focused again after FocusScope tears down
 * its focusin trap when the modal closes. Use with `onCloseAutoFocus={(e) => e.preventDefault()}`.
 */
export function useRestoreOpenerFocus(open: boolean): void {
    const openerRef = useRef<HTMLElement | null>(null);
    const wasOpenRef = useRef(false);

    useLayoutEffect(() => {
        if (open && !wasOpenRef.current) {
            openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        }
        wasOpenRef.current = open;
    }, [open]);

    useEffect(() => {
        if (!open) return;
        return () => {
            const opener = openerRef.current;
            openerRef.current = null;
            if (opener?.isConnected) opener.focus();
        };
    }, [open]);
}
