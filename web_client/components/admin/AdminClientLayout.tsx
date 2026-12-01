'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect } from 'react';
import { ShieldAlert } from 'lucide-react';

import { AdminCommandPalette } from '@/components/admin/AdminCommandPalette';
import { AdminDesktopHeader } from '@/components/admin/AdminDesktopHeader';
import { AdminMobileHeader } from '@/components/admin/AdminMobileHeader';
import { AdminShellProvider } from '@/components/admin/AdminShellContext';
import { AdminSidebar } from '@/components/admin/AdminSidebar';
import { QuoteQuickPeekDrawer } from '@/components/admin/QuoteQuickPeekDrawer';
import { ScallopedPageTransition } from '@/components/ui/ScallopedPageTransition';
import { useAdminMe } from '@/hooks/admin/use-admin';
import { useAuth } from '@/hooks/useAuth';
import { AdminApiError } from '@/lib/admin/admin-api';

/**
 * SYD Control shell (Desktop Modello A + Mobile 1).
 *
 * The proxy already redirected visitors without an (unverified) admin claim;
 * this gate asks the BACKEND (`GET /api/admin/me`, Firebase-verified token +
 * App Check) before rendering anything. Data never comes from here: each page
 * calls /api/admin routes that enforce the role again.
 */
export function AdminClientLayout({ children }: { children: React.ReactNode }) {
  const { user, isInitialized } = useAuth();
  const router = useRouter();
  const me = useAdminMe();

  useEffect(() => {
    if (isInitialized && !user) router.replace('/');
  }, [isInitialized, user, router]);

  if (!isInitialized || !user || me.isPending) {
    return <ScallopedPageTransition isNavigating />;
  }

  if (me.isError) {
    const denied = me.error instanceof AdminApiError && me.error.isAccessDenied;
    const reauth = me.error instanceof AdminApiError && me.error.needsRecentLogin;
    return (
      <main
        data-testid="admin-access-denied"
        className="min-h-screen flex items-center justify-center p-6 bg-canvas text-ink"
      >
        <div className="max-w-md text-center space-y-4 bg-surface shadow-1 rounded-2xl p-8 border border-line">
          <ShieldAlert className="w-10 h-10 mx-auto text-primary-ink" aria-hidden />
          <h1 className="text-xl font-semibold">
            {reauth ? 'Accedi di nuovo' : denied ? 'Accesso riservato' : 'Console non raggiungibile'}
          </h1>
          <p className="text-sm text-ink-muted">
            {reauth
              ? 'Su questo dispositivo la verifica di sicurezza del browser non è disponibile: per la console serve un accesso recente. Esci e accedi di nuovo.'
              : denied
              ? 'Questa area è riservata agli amministratori. Se il ruolo ti è stato assegnato da poco, esci e accedi di nuovo.'
              : 'Il server non ha risposto. Riprova tra qualche istante.'}
          </p>
          <Link href="/" className="inline-block text-sm text-primary-ink hover:underline">
            Torna al sito
          </Link>
        </div>
      </main>
    );
  }

  return (
    <AdminShellProvider>
      <div className="min-h-screen flex bg-canvas text-ink">
        <AdminSidebar me={me.data} />
        <div className="min-w-0 flex-1 flex flex-col">
          <AdminMobileHeader me={me.data} />
          <AdminDesktopHeader />
          <main className="w-full max-w-7xl mx-auto flex-1 px-4 md:px-6 py-6">{children}</main>
        </div>
      </div>
      <AdminCommandPalette />
      <QuoteQuickPeekDrawer />
    </AdminShellProvider>
  );
}
