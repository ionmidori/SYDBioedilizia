'use client';

import { useEffect } from 'react';
import { markPageHydrated } from '@/lib/app-check-hydration';
import { logger } from '@/lib/logger';

/**
 * Global App Check Provider
 * lib/firebase.ts initializes Firebase App Check (reCAPTCHA Enterprise); this
 * tells it when the page is hydrated and reCAPTCHA may start, and logs whether
 * it is on.
 */
export function AppCheckProvider({ children }: { children: React.ReactNode }) {
    useEffect(() => {
        markPageHydrated();

        if (process.env.NEXT_PUBLIC_ENABLE_APP_CHECK === 'true') {
            logger.debug("[AppCheck] 🛡️ Active (Managed via lib/firebase)");
        } else {
            logger.debug("[AppCheck] 🛑 Disabled (Feature Flag)");
        }
    }, []);

    return <>{children}</>;
}
