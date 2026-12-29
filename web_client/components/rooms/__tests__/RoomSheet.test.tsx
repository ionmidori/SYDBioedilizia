import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { RoomSheet } from '../RoomSheet';
import { roomsApi } from '@/lib/rooms-api';
import { confirmationsApi } from '@/lib/confirmations-api';
import type { MediaAsset } from '@/lib/media-utils';
import type { RoomSheet as RoomSheetData } from '@/types/room-sheet';

jest.mock('@/lib/rooms-api', () => ({ roomsApi: { getRoomSheet: jest.fn() } }));
jest.mock('@/lib/confirmations-api', () => ({ confirmationsApi: { getState: jest.fn(), confirm: jest.fn() } }));
let mockFiles: { assets: MediaAsset[]; loaded: boolean; error: string | null } = { assets: [], loaded: true, error: null };
jest.mock('@/hooks/useHouseFiles', () => ({ useHouseFiles: () => mockFiles }));

const getRoomSheet = roomsApi.getRoomSheet as jest.Mock;
const confirm = confirmationsApi.confirm as jest.Mock;

const EMPTY_BRIEF = { criticalities: [], decisions: [], open_questions: [] };
const SHEET: RoomSheetData = {
  room: {
    room_id: 'bagno1',
    label: 'Bagno',
    room_type: 'bagno',
    summary: 'Bagno da rifare con doccia',
    brief: { ...EMPTY_BRIEF, floor_mq: 6, fixtures: 'Vasca e lavabo', decisions: ['Doccia al posto della vasca'] },
    archived: false,
  },
  section: {
    section_key: 'bagno1',
    label: 'Bagno',
    pending: true,
    measures: [{ name: 'mq_pareti', label: 'superficie pareti', value: null, source: null, proposed: null, candidates: [] }],
    element_choices: [],
    package_choices: [],
    windows: [],
  },
  works: [
    { description: 'Demolizione pavimento', qty: 6, unit: 'mq' },
    { description: 'Posa piatto doccia', qty: 1, unit: 'cad' },
  ],
  editable: true,
  precision: 70,
};

const asset = (id: string, roomId: string | null, type: MediaAsset['type'] = 'image'): MediaAsset => ({
  id,
  type,
  url: `https://example.test/${id}.jpg`,
  thumbnail: `https://example.test/${id}.jpg`,
  title: id,
  timestamp: new Date(0),
  metadata: { roomId },
});

function renderSheet() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RoomSheet projectId="chat-1" roomId="bagno1" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  getRoomSheet.mockReset();
  confirm.mockReset();
  mockFiles = { assets: [], loaded: true, error: null };
});

describe('RoomSheet', () => {
  describe('clear facts (critique P1)', () => {
    const MEASURED = { ...EMPTY_BRIEF, floor_mq: 6, height_m: 2.7, fixtures: 'Vasca e lavabo' };

    it('does not repeat in the summary the measures the section already shows', async () => {
      const withFloor = { ...SHEET.section!, measures: [...SHEET.section!.measures, { name: 'mq', label: 'pavimento della stanza (m²)', value: 6, source: 'confirmed' as const, proposed: null, candidates: [] }] };
      getRoomSheet.mockResolvedValue({ ...SHEET, section: withFloor, room: { ...SHEET.room, brief: MEASURED } });
      renderSheet();

      const brief = await screen.findByTestId('room-sheet-brief');
      expect(within(brief).queryByText('Pavimento')).not.toBeInTheDocument();
      expect(within(brief).getByText('Altezza')).toBeInTheDocument();
      expect(within(brief).getByText('Vasca e lavabo')).toBeInTheDocument();
    });

    it('keeps in the summary the measures the section does not show', async () => {
      // The section has only walls (mq_pareti): floor, height and size stay in the summary.
      getRoomSheet.mockResolvedValue({
        ...SHEET,
        room: { ...SHEET.room, brief: { ...EMPTY_BRIEF, floor_mq: 6, walls_mq: 18, height_m: 2.7, length_m: 3, width_m: 2 } },
      });
      renderSheet();

      const brief = await screen.findByTestId('room-sheet-brief');
      expect(within(brief).getByText('Pavimento')).toBeInTheDocument();
      expect(within(brief).getByText('Altezza')).toBeInTheDocument();
      expect(within(brief).getByText('Dimensioni')).toBeInTheDocument();
      expect(within(brief).queryByText('Pareti')).not.toBeInTheDocument();
    });

    it('keeps the measures in the summary when there is no section', async () => {
      getRoomSheet.mockResolvedValue({ ...SHEET, section: null, room: { ...SHEET.room, brief: MEASURED } });
      renderSheet();

      const brief = await screen.findByTestId('room-sheet-brief');
      expect(within(brief).getByText('Pavimento')).toBeInTheDocument();
      expect(within(brief).getByText('6 m²')).toBeInTheDocument();
    });

    it('counts with the word, outside the heading', async () => {
      getRoomSheet.mockResolvedValue(SHEET);
      renderSheet();

      expect(await screen.findByRole('heading', { name: 'Riepilogo della stanza' })).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Lavori' })).toBeInTheDocument();
      expect(within(screen.getByTestId('room-sheet-works')).getByText('2 lavori')).toBeInTheDocument();
      expect(within(screen.getByTestId('room-sheet-brief')).getByText('3 voci')).toBeInTheDocument();
    });
  });

  it('shows a skeleton while loading, not a spinner', () => {
    getRoomSheet.mockReturnValue(new Promise(() => {}));
    renderSheet();

    expect(screen.getByTestId('room-sheet-skeleton')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Carico la scheda');
  });

  it('shows the error in the sheet with "Riprova"', async () => {
    getRoomSheet.mockRejectedValueOnce(new Error('boom')).mockResolvedValueOnce(SHEET);
    renderSheet();

    expect(await screen.findByRole('alert')).toHaveTextContent('Non riusciamo a leggere la scheda');
    await userEvent.click(screen.getByRole('button', { name: 'Riprova' }));

    expect(await screen.findByText('Bagno da rifare con doccia')).toBeInTheDocument();
  });

  it('puts the blocks in task order: precision, to complete, photos, summary, works', async () => {
    getRoomSheet.mockResolvedValue(SHEET);
    mockFiles = { ...mockFiles, assets: [asset('f1', 'bagno1')] };
    renderSheet();
    await screen.findByText('Bagno da rifare con doccia');

    const order = [
      screen.getByText('Stima precisa al 70 %'),
      screen.getByText('Da completare'),
      screen.getByRole('heading', { name: /Foto e render/ }),
      screen.getByText(/Riepilogo della stanza/),
      screen.getByText(/Lavori/),
    ];
    for (let i = 1; i < order.length; i++) {
      expect(order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });

  it('shows the room type and no "Archiviata" badge for a live room', async () => {
    getRoomSheet.mockResolvedValue(SHEET);
    renderSheet();

    expect(await screen.findByText('Bagno da rifare con doccia')).toBeInTheDocument();
    expect(screen.queryByText('Archiviata')).not.toBeInTheDocument();
  });

  describe('precision in the header (critique P2)', () => {
    it('shows the meter in the header, with the invite while measures wait', async () => {
      getRoomSheet.mockResolvedValue(SHEET);
      renderSheet();

      const meter = await screen.findByRole('meter', { name: 'Precisione della stima' });
      expect(meter.closest('header')).not.toBeNull();
      expect(screen.getByText('Conferma le misure per migliorarla.')).toBeInTheDocument();
    });

    it('has no invite for an archived room, which cannot be changed', async () => {
      getRoomSheet.mockResolvedValue({ ...SHEET, editable: false, room: { ...SHEET.room, archived: true } });
      renderSheet();

      expect(await screen.findByRole('meter', { name: 'Precisione della stima' })).toBeInTheDocument();
      expect(screen.queryByText('Conferma le misure per migliorarla.')).not.toBeInTheDocument();
    });

    it('has no invite when nothing waits', async () => {
      getRoomSheet.mockResolvedValue({ ...SHEET, section: { ...SHEET.section!, pending: false } });
      renderSheet();

      expect(await screen.findByRole('meter', { name: 'Precisione della stima' })).toBeInTheDocument();
      expect(screen.queryByText('Conferma le misure per migliorarla.')).not.toBeInTheDocument();
    });

    it('has no meter without a precision', async () => {
      getRoomSheet.mockResolvedValue({ ...SHEET, precision: null });
      renderSheet();

      await screen.findByText('Bagno da rifare con doccia');
      expect(screen.queryByRole('meter')).not.toBeInTheDocument();
    });
  });

  describe('less noise (critique P2)', () => {
    const header = () => screen.getByText('Bagno da rifare con doccia').closest('header') as HTMLElement;

    it('does not repeat the type when the name says it already', async () => {
      getRoomSheet.mockResolvedValue(SHEET);
      renderSheet();

      await screen.findByText('Bagno da rifare con doccia');
      expect(within(header()).queryByText('Bagno')).not.toBeInTheDocument();
    });

    it('shows the type when the name is another', async () => {
      getRoomSheet.mockResolvedValue({ ...SHEET, room: { ...SHEET.room, label: 'Bagno ospiti' } });
      renderSheet();

      await screen.findByText('Bagno da rifare con doccia');
      expect(within(header()).getByText('Bagno')).toBeInTheDocument();
    });

    it('opens the summary and keeps the works closed', async () => {
      getRoomSheet.mockResolvedValue(SHEET);
      renderSheet();

      expect(await screen.findByTestId('room-sheet-brief')).toHaveAttribute('open');
      expect(screen.getByTestId('room-sheet-works')).not.toHaveAttribute('open');
    });

    it('groups the items of one list under one voice', async () => {
      getRoomSheet.mockResolvedValue({
        ...SHEET,
        room: { ...SHEET.room, brief: { ...EMPTY_BRIEF, decisions: ['Doccia al posto della vasca', 'Sanitari sospesi'] } },
      });
      renderSheet();

      const brief = await screen.findByTestId('room-sheet-brief');
      expect(within(brief).getAllByText('Decisione')).toHaveLength(1);
      const items = within(brief).getAllByRole('listitem');
      expect(items.map((item) => item.textContent)).toEqual(['Doccia al posto della vasca', 'Sanitari sospesi']);
      expect(within(brief).getByText('1 voce')).toBeInTheDocument();
    });
  });

  it('marks an archived room', async () => {
    getRoomSheet.mockResolvedValue({ ...SHEET, room: { ...SHEET.room, archived: true } });
    renderSheet();

    expect(await screen.findByText('Archiviata')).toBeInTheDocument();
  });

  it('lists the works in words, never a quantity or a price, with their count', async () => {
    getRoomSheet.mockResolvedValue(SHEET);
    renderSheet();

    const works = await screen.findByTestId('room-sheet-works');
    expect(within(works).getByText('2 lavori')).toBeInTheDocument();
    expect(within(works).getByText('Demolizione pavimento')).toBeInTheDocument();
    expect(within(works).queryByText('6 m²')).not.toBeInTheDocument();
    expect(within(works).queryByText('1 pz')).not.toBeInTheDocument();
    expect(works).not.toHaveTextContent('€');
  });

  it('counts the summary voices of the brief', async () => {
    getRoomSheet.mockResolvedValue(SHEET);
    renderSheet();

    const brief = await screen.findByTestId('room-sheet-brief');
    // Floor (the section shows only the walls), fixtures, one decision.
    expect(within(brief).getByText('3 voci')).toBeInTheDocument();
    expect(within(brief).getByText('Doccia al posto della vasca')).toBeInTheDocument();
  });

  it('shows only the photos and renders of this room, and opens one large', async () => {
    getRoomSheet.mockResolvedValue(SHEET);
    mockFiles = {
      ...mockFiles,
      assets: [asset('mine', 'bagno1'), asset('render', 'bagno1', 'render'), asset('other', 'cucina1'), asset('video', 'bagno1', 'video')],
    };
    renderSheet();

    const photos = await screen.findByRole('list', { name: 'Foto e render del Bagno' });
    const buttons = within(photos).getAllByRole('button');
    expect(buttons).toHaveLength(2);
    expect(within(photos).getAllByRole('img')[0]).toHaveAttribute('loading', 'lazy');

    expect(buttons[0]).not.toHaveTextContent('Immagine generata con IA');
    expect(buttons[1]).toHaveTextContent('Immagine generata con IA');

    await userEvent.click(buttons[0]);

    const viewer = await screen.findByRole('dialog', { name: 'Foto 1 del Bagno' });
    expect(within(viewer).getByRole('img')).toHaveAttribute('src', 'https://example.test/mine.jpg');
    expect(within(viewer).queryByText('Immagine generata con IA')).not.toBeInTheDocument();
    expect(within(viewer).queryByText(/Arredi ed elettrodomestici/)).not.toBeInTheDocument();

    await userEvent.keyboard('{Escape}');
    await userEvent.click(buttons[1]);
    const render = await screen.findByRole('dialog', { name: 'Render 2 del Bagno' });
    expect(within(render).getByText('Immagine generata con IA')).toBeInTheDocument();
    expect(within(render).getByText(/Arredi ed elettrodomestici/)).toBeInTheDocument();
  });

  it('closing the photo gives the focus back to its thumbnail', async () => {
    getRoomSheet.mockResolvedValue(SHEET);
    mockFiles = { ...mockFiles, assets: [asset('mine', 'bagno1'), asset('second', 'bagno1')] };
    renderSheet();
    const photos = await screen.findByRole('list', { name: 'Foto e render del Bagno' });
    const second = within(photos).getAllByRole('button')[1];

    await userEvent.click(second);
    await screen.findByRole('dialog', { name: 'Foto 2 del Bagno' });
    await userEvent.keyboard('{Escape}');

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(second).toHaveFocus();
  });

  it('explains each empty block with one line', async () => {
    getRoomSheet.mockResolvedValue({ ...SHEET, room: { ...SHEET.room, brief: EMPTY_BRIEF }, section: null, works: [], precision: null });
    renderSheet();

    expect(await screen.findByText('Le foto che invii in chat per il Bagno compaiono qui.')).toBeInTheDocument();
    expect(screen.getByText(/Quando racconti a SYD com'è il Bagno/)).toBeInTheDocument();
    expect(screen.getByText(/I lavori compaiono qui/)).toBeInTheDocument();
    expect(screen.queryByText('Da completare')).not.toBeInTheDocument();
  });

  it('shows the same rows of windows as the card, each with its "Modifica"', async () => {
    const window = { kind: 'finestra' as const, count: 2, width_m: 1.2, height_m: 1.4, opening: 'battente' as const, source: 'declared' as const };
    getRoomSheet.mockResolvedValue({ ...SHEET, section: { ...SHEET.section!, windows: [window] } });
    renderSheet();

    expect(await screen.findByText('1,20 × 1,40 m')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Modifica 2 finestre' })).toBeInTheDocument();
  });

  it('shows the same package choices as the card, each with its "Modifica"', async () => {
    const choice = {
      assembly_id: 'ASM-PAVIMENTO',
      choice: 'materiale_pavimento',
      label: 'Materiale del pavimento',
      option: 'gres',
      confirmed: false,
      defaulted: false,
      options: [{ option: 'gres', label: 'Gres' }],
    };
    getRoomSheet.mockResolvedValue({ ...SHEET, section: { ...SHEET.section!, package_choices: [choice] } });
    renderSheet();

    expect(await screen.findByText('Gres')).toBeInTheDocument();
    expect(screen.getByText('dalla tua descrizione')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Modifica Materiale del pavimento' })).toBeInTheDocument();
  });

  it('after a refused save of the windows shows the new row, and a second "Conferma" keeps it', async () => {
    const shown = { kind: 'finestra' as const, count: 2, width_m: 1.2, height_m: 1.4, opening: 'battente' as const };
    const added = { kind: 'porta_finestra' as const, count: 1, width_m: null, height_m: null, opening: null };
    const sheet = (rows: (typeof shown | typeof added)[]) => ({
      ...SHEET,
      section: { ...SHEET.section!, windows: rows.map((row) => ({ ...row, source: 'declared' as const })) },
    });
    getRoomSheet.mockResolvedValue(sheet([shown]));
    confirm.mockImplementationOnce(() => {
      getRoomSheet.mockResolvedValue(sheet([shown, added]));
      return Promise.reject({ message: 'Le finestre sono cambiate nel frattempo.' });
    });
    confirm.mockResolvedValue({ recalculated: true, blocked_sections: [], state: { sections: [], editable: true, precision: 70 } });
    renderSheet();

    await userEvent.click(await screen.findByRole('button', { name: 'Modifica 2 finestre' }));
    const editor = screen.getByRole('group', { name: /^Modifica 2 finestre/ });
    await userEvent.click(within(editor).getByRole('button', { name: 'Conferma' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Le finestre sono cambiate nel frattempo.');
    expect(screen.getByText('1 porta-finestra')).toBeInTheDocument();
    await userEvent.click(within(screen.getByRole('group', { name: /^Modifica 2 finestre/ })).getByRole('button', { name: 'Conferma' }));

    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(2));
    expect(confirm.mock.calls[1][2]).toMatchObject({ windows: [shown, added], windows_before: [shown, added] });
  });

  it('closes the window editor of the sheet when its place now holds another row', async () => {
    const row = (count: number) => ({ kind: 'finestra' as const, count, width_m: 1.2, height_m: 1.4, opening: 'battente' as const, source: 'declared' as const });
    const sheet = (counts: number[]) => ({ ...SHEET, section: { ...SHEET.section!, windows: counts.map(row) } });
    getRoomSheet.mockResolvedValue(sheet([1, 2, 3]));
    confirm.mockImplementationOnce(() => {
      getRoomSheet.mockResolvedValue(sheet([2, 3]));
      return Promise.reject({ message: 'Le finestre sono cambiate nel frattempo.' });
    });
    renderSheet();

    await userEvent.click(await screen.findByRole('button', { name: 'Modifica 2 finestre, riga 2' }));
    await userEvent.click(screen.getByRole('button', { name: 'Togli questa riga' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Le finestre sono cambiate nel frattempo.');
    expect(screen.queryByRole('button', { name: 'Togli questa riga' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Modifica 3 finestre, riga 2' })).toBeEnabled();
  });

  it('confirms what is missing from the sheet', async () => {
    getRoomSheet.mockResolvedValue(SHEET);
    confirm.mockResolvedValue({ recalculated: true, blocked_sections: [], state: { sections: [], editable: true, precision: 70 } });
    renderSheet();

    await userEvent.type(await screen.findByLabelText('Superficie pareti'), '18');
    await userEvent.click(screen.getByRole('button', { name: 'Conferma' }));

    await waitFor(() =>
      expect(confirm).toHaveBeenCalledWith('chat-1', 'bagno1', { measures: [{ name: 'mq_pareti', value: 18 }], element_choices: [] }),
    );
  });
});
