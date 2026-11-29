'use client';

import * as React from 'react';

export interface DashboardDrawerContextValue {
    activeRoomId: string | null;
    houseDetailsOpen: boolean;
    uploadRoomId: string | null | undefined;
    uploadOpen: boolean;
    openRoom: (roomId: string) => void;
    openHouseDetails: () => void;
    openUpload: (roomId?: string | null) => void;
    closeAll: () => void;
}

const DashboardDrawerContext = React.createContext<DashboardDrawerContextValue | undefined>(undefined);

export function DashboardDrawerProvider({ children }: { children: React.ReactNode }) {
    const [activeRoomId, setActiveRoomId] = React.useState<string | null>(null);
    const [houseDetailsOpen, setHouseDetailsOpen] = React.useState(false);
    const [uploadOpen, setUploadOpen] = React.useState(false);
    const [uploadRoomId, setUploadRoomId] = React.useState<string | null | undefined>(undefined);

    const openRoom = React.useCallback((roomId: string) => {
        setHouseDetailsOpen(false);
        setUploadOpen(false);
        setUploadRoomId(undefined);
        setActiveRoomId(roomId);
    }, []);

    const openHouseDetails = React.useCallback(() => {
        setActiveRoomId(null);
        setUploadOpen(false);
        setUploadRoomId(undefined);
        setHouseDetailsOpen(true);
    }, []);

    const openUpload = React.useCallback((roomId?: string | null) => {
        setActiveRoomId(null);
        setHouseDetailsOpen(false);
        setUploadRoomId(roomId);
        setUploadOpen(true);
    }, []);

    const closeAll = React.useCallback(() => {
        setActiveRoomId(null);
        setHouseDetailsOpen(false);
        setUploadOpen(false);
        setUploadRoomId(undefined);
    }, []);

    const value = React.useMemo<DashboardDrawerContextValue>(
        () => ({
            activeRoomId,
            houseDetailsOpen,
            uploadRoomId,
            uploadOpen,
            openRoom,
            openHouseDetails,
            openUpload,
            closeAll,
        }),
        [activeRoomId, houseDetailsOpen, uploadRoomId, uploadOpen, openRoom, openHouseDetails, openUpload, closeAll],
    );

    return (
        <DashboardDrawerContext.Provider value={value}>
            {children}
        </DashboardDrawerContext.Provider>
    );
}

export function useDashboardDrawers(): DashboardDrawerContextValue {
    const ctx = React.useContext(DashboardDrawerContext);
    if (!ctx) {
        throw new Error('useDashboardDrawers must be used within a DashboardDrawerProvider');
    }
    return ctx;
}
