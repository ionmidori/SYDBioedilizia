'use client';

import { useEffect } from 'react';
import { logger } from '@/lib/logger';

/**
 * Global App Check Provider
 * Logs whether Firebase App Check (reCAPTCHA Enterprise) is on; lib/firebase.ts
 * initializes it.
 */
export function AppCheckProvider({ children }: { children: React.ReactNode }) {
    useEffect(() => {
        if (typeof window === 'undefined') return;

        if (process.env.NEXT_PUBLIC_ENABLE_APP_CHECK === 'true') {
            logger.debug("[AppCheck] 🛡️ Active (Managed via lib/firebase)");
        } else {
            logger.debug("[AppCheck] 🛑 Disabled (Feature Flag)");
        }
    }, []);

    return <>{children}</>;
}
