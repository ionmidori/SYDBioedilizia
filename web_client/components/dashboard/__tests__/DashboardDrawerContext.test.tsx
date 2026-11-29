import React from 'react';
import { renderHook, act } from '@testing-library/react';
import { DashboardDrawerProvider, useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';

function wrapper({ children }: { children: React.ReactNode }) {
    return <DashboardDrawerProvider>{children}</DashboardDrawerProvider>;
}

describe('DashboardDrawerContext', () => {
    it('keeps drawers mutually exclusive across openRoom, openHouseDetails, openUpload, and closeAll', () => {
        const { result } = renderHook(() => useDashboardDrawers(), { wrapper });

        expect(result.current.activeRoomId).toBeNull();
        expect(result.current.houseDetailsOpen).toBe(false);
        expect(result.current.uploadOpen).toBe(false);

        act(() => result.current.openRoom('bagno'));
        expect(result.current.activeRoomId).toBe('bagno');
        expect(result.current.houseDetailsOpen).toBe(false);
        expect(result.current.uploadOpen).toBe(false);

        act(() => result.current.openHouseDetails());
        expect(result.current.houseDetailsOpen).toBe(true);
        expect(result.current.activeRoomId).toBeNull();
        expect(result.current.uploadOpen).toBe(false);

        act(() => result.current.openUpload('bagno'));
        expect(result.current.uploadOpen).toBe(true);
        expect(result.current.uploadRoomId).toBe('bagno');
        expect(result.current.houseDetailsOpen).toBe(false);
        expect(result.current.activeRoomId).toBeNull();

        act(() => result.current.closeAll());
        expect(result.current.activeRoomId).toBeNull();
        expect(result.current.houseDetailsOpen).toBe(false);
        expect(result.current.uploadOpen).toBe(false);
        expect(result.current.uploadRoomId).toBeUndefined();
    });
});
