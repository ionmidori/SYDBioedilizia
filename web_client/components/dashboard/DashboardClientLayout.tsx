'use client';

import { useEffect, useMemo } from 'react';
import { useRouter } from 'next/navigation';
import { InactivityWarningDialog } from '@/components/auth/InactivityWarningDialog';
import ChatWidget from '@/components/chat/ChatWidget';
import { AppSidebar } from '@/components/dashboard/AppSidebar';
import { DashboardDesktopHeader } from '@/components/dashboard/DashboardDesktopHeader';
import {
    DashboardDrawerProvider,
    useDashboardDrawers,
} from '@/components/dashboard/DashboardDrawerContext';
import { DashboardHeader } from '@/components/dashboard/DashboardHeader';
import { FileUploader } from '@/components/dashboard/FileUploader';
import { OnboardingTour } from '@/components/dashboard/OnboardingTour';
import { SidebarProvider } from '@/components/dashboard/SidebarProvider';
import { HouseDetailsDrawer } from '@/components/house/HouseDetailsDrawer';
import { RoomQuickPeekDrawer } from '@/components/house/RoomQuickPeekDrawer';
import { WithHouseChat } from '@/components/house/WithHouseChat';
import { ResponsiveDrawer } from '@/components/ui/responsive-drawer';
import { ScallopedPageTransition } from '@/components/ui/ScallopedPageTransition';
import { useAuth } from '@/hooks/useAuth';
import { useChatContext } from '@/hooks/useChatContext';
import { useInactivityLogout } from '@/hooks/useInactivityLogout';

export function DashboardClientLayout({
    children,
}: {
    children: React.ReactNode;
}) {
    const { logout, user, isInitialized } = useAuth();
    const router = useRouter();

    // Protection Logic: Redirect if not authenticated (or anonymous) after initialization
    useEffect(() => {
        if (isInitialized && (!user || user.isAnonymous)) {
            router.push('/');
        }
    }, [isInitialized, user, router]);

    // Enable inactivity detection only for authenticated (non-anonymous) users
    const inactivityConfig = useMemo(
        () => ({
            timeoutMinutes: 30,
            warningMinutes: 2,
            onLogout: logout,
            enabled: !!user && !user.isAnonymous,
        }),
        [user, logout],
    );

    const { showWarning, secondsRemaining, extendSession } = useInactivityLogout(inactivityConfig);

    // Show loading state while initializing
    if (!isInitialized) {
        return <ScallopedPageTransition isNavigating />;
    }

    // Redirect fires via useEffect; show loader while Firebase session restores
    if (!user || user.isAnonymous) {
        return <ScallopedPageTransition isNavigating />;
    }

    return (
        <SidebarProvider>
            <DashboardDrawerProvider>
                <DashboardContent
                    showWarning={showWarning}
                    secondsRemaining={secondsRemaining}
                    extendSession={extendSession}
                    logout={logout}
                >
                    {children}
                </DashboardContent>
                <DashboardSharedDrawers />
                <OnboardingTour />
            </DashboardDrawerProvider>
        </SidebarProvider>
    );
}

function DashboardSharedDrawers() {
    const { userChatId, activeRoomId: chatActiveRoomId } = useChatContext();
    const { uploadOpen, uploadRoomId, closeAll } = useDashboardDrawers();

    return (
        <>
            {userChatId && (
                <>
                    <RoomQuickPeekDrawer chatId={userChatId} />
                    <HouseDetailsDrawer chatId={userChatId} />
                </>
            )}

            <ResponsiveDrawer
                open={uploadOpen}
                onOpenChange={(nextOpen) => {
                    if (!nextOpen) closeAll();
                }}
                title="Carica media"
                description="Aggiungi foto, video o documenti alla tua casa."
            >
                <div className="p-4 md:p-0" data-vaul-no-drag>
                    <WithHouseChat>
                        {(chatId) => (
                            <FileUploader
                                projectId={chatId}
                                roomId={uploadRoomId !== undefined ? uploadRoomId : chatActiveRoomId}
                                onUploadComplete={closeAll}
                            />
                        )}
                    </WithHouseChat>
                </div>
            </ResponsiveDrawer>
        </>
    );
}

function DashboardContent({
    children,
    showWarning,
    secondsRemaining,
    extendSession,
    logout,
}: {
    children: React.ReactNode;
    showWarning: boolean;
    secondsRemaining: number;
    extendSession: () => void;
    logout: () => Promise<void>;
}) {
    return (
        <>
            <div className="flex min-h-[100dvh] w-full bg-canvas text-ink relative">
                {/* Desktop Modello B Sidebar */}
                <AppSidebar />

                {/* Main Content Area */}
                <div className="flex-1 flex flex-col min-w-0 relative w-full">
                    <DashboardDesktopHeader />
                    <DashboardHeader />
                    <main className="flex-1 min-h-0 pb-[calc(8.5rem+env(safe-area-inset-bottom))] md:pb-40">
                        {children}
                    </main>

                    <ChatWidget variant="floating" showWelcomeBadge={false} />
                </div>
            </div>

            <InactivityWarningDialog
                open={showWarning}
                secondsRemaining={secondsRemaining}
                onExtend={extendSession}
                onLogout={logout}
            />
        </>
    );
}
