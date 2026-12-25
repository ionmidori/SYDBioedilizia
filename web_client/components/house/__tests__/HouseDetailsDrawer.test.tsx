import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { HouseDetailsDrawer } from '../HouseDetailsDrawer';

let mockProject: { data?: unknown; isLoading: boolean; isFetching: boolean; error: Error | null };
jest.mock('@/hooks/use-project', () => ({ useProject: () => mockProject }));
jest.mock('@/components/dashboard/DashboardDrawerContext', () => ({
    useDashboardDrawers: () => ({ houseDetailsOpen: true, closeAll: jest.fn() }),
}));
jest.mock('@/components/ui/responsive-drawer', () => ({
    ResponsiveDrawer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));
jest.mock('@/components/dashboard/ConstructionDetailsForm', () => ({
    __esModule: true,
    default: () => <form aria-label="Dettagli" />,
}));

describe('HouseDetailsDrawer', () => {
    it('shows no alert while a house that was missing is asked for again', () => {
        mockProject = { data: null, isLoading: false, isFetching: true, error: null };
        render(<HouseDetailsDrawer chatId="chat-1" />);

        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(screen.queryByRole('form')).not.toBeInTheDocument();
    });

    it('says so when the house is missing', () => {
        mockProject = { data: null, isLoading: false, isFetching: false, error: null };
        render(<HouseDetailsDrawer chatId="chat-1" />);

        expect(screen.getByRole('alert')).toHaveTextContent('Non riusciamo a leggere i dettagli della tua casa');
    });

    it('keeps the form while the house is read again', () => {
        mockProject = { data: { session_id: 'chat-1' }, isLoading: false, isFetching: true, error: null };
        render(<HouseDetailsDrawer chatId="chat-1" />);

        expect(screen.getByRole('form')).toBeInTheDocument();
    });
});
