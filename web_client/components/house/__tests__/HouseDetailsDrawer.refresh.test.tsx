import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { PROJECT_QUERY_KEY } from '@/hooks/use-project';
import { projectsApi } from '@/lib/projects-api';
import { HouseDetailsDrawer } from '../HouseDetailsDrawer';

// The real form and the real query: what is checked is what the client keeps on
// screen when the house, already shown, is read again.
jest.mock('@/lib/projects-api', () => ({
    projectsApi: { getProject: jest.fn(), updateProjectDetails: jest.fn() },
}));
jest.mock('@/components/dashboard/DashboardDrawerContext', () => ({
    useDashboardDrawers: () => ({ houseDetailsOpen: true, closeAll: jest.fn() }),
}));
jest.mock('@/components/ui/responsive-drawer', () => ({
    ResponsiveDrawer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));

const getProject = jest.mocked(projectsApi.getProject);
const updateProjectDetails = jest.mocked(projectsApi.updateProjectDetails);

type House = NonNullable<Awaited<ReturnType<typeof projectsApi.getProject>>>;
type Details = NonNullable<House['construction_details']>;

const DETAILS: Details = {
    id: 'chat-1',
    footage_sqm: 90,
    property_type: 'apartment',
    address: { street: 'Via Roma 1', city: 'Milano', zip: '20121' },
    budget_cap: 50000,
    technical_notes: undefined,
    renovation_constraints: [],
};

const house = (changes: Partial<Details> = {}): House => ({
    session_id: 'chat-1',
    title: 'Casa',
    user_id: 'u1',
    status: 'draft',
    thumbnail_url: undefined,
    original_image_url: undefined,
    message_count: 0,
    created_at: '2026-12-25T10:00:00Z',
    updated_at: '2026-12-25T10:00:00Z',
    construction_details: { ...DETAILS, ...changes },
});

function open(client = new QueryClient({ defaultOptions: { queries: { retryDelay: 0 } } })) {
    render(
        <QueryClientProvider client={client}>
            <HouseDetailsDrawer chatId="chat-1" />
        </QueryClientProvider>,
    );
    return client;
}

/** The house is on screen; every later read of it fails. */
async function openThenFailReads() {
    getProject.mockResolvedValueOnce(house()).mockRejectedValue(new Error('offline'));
    const client = open();
    await screen.findByLabelText(/Città/);
    return client;
}

const readFailed = (client: QueryClient) =>
    waitFor(() => expect(client.getQueryState(PROJECT_QUERY_KEY('chat-1'))?.status).toBe('error'));

beforeEach(() => {
    jest.resetAllMocks();
});

describe('HouseDetailsDrawer when the house cannot be read again', () => {
    it('keeps what the client is writing', async () => {
        const user = userEvent.setup();
        const client = await openThenFailReads();
        await user.type(screen.getByLabelText(/Vincoli e Note/), 'Parete portante');

        await act(() => client.invalidateQueries({ queryKey: PROJECT_QUERY_KEY('chat-1') }));
        await readFailed(client);

        expect(screen.getByLabelText(/Vincoli e Note/)).toHaveValue('Parete portante');
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('still says that the details were saved', async () => {
        const user = userEvent.setup();
        updateProjectDetails.mockResolvedValue(undefined);
        const client = await openThenFailReads();

        await user.click(screen.getByRole('button', { name: 'Salva Configurazione' }));
        await readFailed(client);

        expect(await screen.findByRole('status')).toHaveTextContent('Dettagli della casa aggiornati.');
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('says so when the house was never read', async () => {
        getProject.mockRejectedValue(new Error('offline'));
        open();

        expect(await screen.findByRole('alert')).toHaveTextContent('Non riusciamo a leggere i dettagli della tua casa');
        expect(screen.queryByLabelText(/Città/)).not.toBeInTheDocument();
    });
});

describe('HouseDetailsDrawer when the house has changed', () => {
    it('shows the new data and keeps the fields being edited', async () => {
        const user = userEvent.setup();
        updateProjectDetails.mockResolvedValue(undefined);
        getProject
            .mockResolvedValueOnce(house())
            .mockResolvedValue(house({ footage_sqm: 120, technical_notes: 'Dalla chat', renovation_constraints: ['Condominio'] }));
        const client = open();
        const city = await screen.findByLabelText(/Città/);
        await user.clear(city);
        await user.type(city, 'Roma');

        await act(() => client.invalidateQueries({ queryKey: PROJECT_QUERY_KEY('chat-1') }));

        await waitFor(() => expect(screen.getByLabelText(/Metratura/)).toHaveValue(120));
        expect(screen.getByLabelText(/Vincoli e Note/)).toHaveValue('Dalla chat');
        expect(screen.getByLabelText(/Città/)).toHaveValue('Roma');

        await user.click(screen.getByRole('button', { name: 'Salva Configurazione' }));
        await waitFor(() => expect(updateProjectDetails).toHaveBeenCalledWith('chat-1', {
            ...DETAILS,
            footage_sqm: 120,
            technical_notes: 'Dalla chat',
            renovation_constraints: ['Condominio'],
            address: { ...DETAILS.address, city: 'Roma' },
        }));
    });

    it('empties a note that was removed elsewhere', async () => {
        getProject.mockResolvedValueOnce(house({ technical_notes: 'Vecchia' })).mockResolvedValue(house());
        const client = open();
        expect(await screen.findByLabelText(/Vincoli e Note/)).toHaveValue('Vecchia');

        await act(() => client.invalidateQueries({ queryKey: PROJECT_QUERY_KEY('chat-1') }));

        await waitFor(() => expect(screen.getByLabelText(/Vincoli e Note/)).toHaveValue(''));
    });
});

describe('HouseDetailsDrawer after a save', () => {
    it('"Ripristina Campi" goes back to what was saved, even if the house cannot be read again', async () => {
        const user = userEvent.setup();
        updateProjectDetails.mockResolvedValue(undefined);
        const client = await openThenFailReads();
        const notes = () => screen.getByLabelText(/Vincoli e Note/);
        await user.type(notes(), 'Salvata');
        await user.click(screen.getByRole('button', { name: 'Salva Configurazione' }));
        await readFailed(client);
        await screen.findByRole('status');

        await user.type(notes(), ' e poi altro');
        await user.click(screen.getByRole('button', { name: 'Ripristina Campi' }));

        expect(notes()).toHaveValue('Salvata');
    });

    it('opens again with what was saved, even if the house cannot be read again', async () => {
        const user = userEvent.setup();
        updateProjectDetails.mockResolvedValue(undefined);
        const client = await openThenFailReads();
        const budget = () => screen.getByLabelText(/Budget/);
        await user.clear(budget());
        await user.type(budget(), '80000');
        await user.click(screen.getByRole('button', { name: 'Salva Configurazione' }));
        await readFailed(client);
        await screen.findByRole('status');

        cleanup();
        open(client);

        expect(budget()).toHaveValue(80000);
    });

    it('lets a saved field follow newer data again', async () => {
        const user = userEvent.setup();
        updateProjectDetails.mockResolvedValue(undefined);
        getProject
            .mockResolvedValueOnce(house())
            .mockResolvedValueOnce(house({ technical_notes: 'Salvata' }))
            .mockResolvedValue(house({ technical_notes: 'Dalla chat' }));
        const client = open();
        await user.type(await screen.findByLabelText(/Vincoli e Note/), 'Salvata');
        await user.click(screen.getByRole('button', { name: 'Salva Configurazione' }));
        await screen.findByRole('status');

        await act(() => client.invalidateQueries({ queryKey: PROJECT_QUERY_KEY('chat-1') }));

        await waitFor(() => expect(screen.getByLabelText(/Vincoli e Note/)).toHaveValue('Dalla chat'));
    });

    it('keeps what is written while the save is under way', async () => {
        const user = userEvent.setup();
        let saved = () => {};
        updateProjectDetails.mockReturnValue(new Promise<void>((resolve) => { saved = resolve; }));
        getProject.mockResolvedValueOnce(house()).mockResolvedValue(house({ technical_notes: 'Prima' }));
        open();
        const notes = await screen.findByLabelText(/Vincoli e Note/);
        await user.type(notes, 'Prima');
        await user.click(screen.getByRole('button', { name: 'Salva Configurazione' }));
        await waitFor(() => expect(updateProjectDetails).toHaveBeenCalled());

        await user.type(notes, ' e dopo');
        await act(async () => saved());
        await screen.findByRole('status');

        expect(screen.getByLabelText(/Vincoli e Note/)).toHaveValue('Prima e dopo');
    });
});
