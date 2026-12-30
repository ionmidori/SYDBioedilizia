import { act, renderHook } from '@testing-library/react';
import { confirmationsApi } from '@/lib/confirmations-api';
import { createQueryWrapper } from '@/test-utils/query';
import type { ConfirmationState } from '@/types/confirmation';
import { CONFIRMATIONS_QUERY_KEY } from '../use-confirmations';
import { CARD_WAIT_MS, useCardHold } from '../use-card-hold';

jest.mock('@/lib/confirmations-api', () => ({
  confirmationsApi: { getState: jest.fn(), confirm: jest.fn() },
}));
const getState = confirmationsApi.getState as jest.Mock;

const QUESTION = 'In Camera vedo 3 finestre: le cambiamo tutte o una sola?';
const ASKING = `Ho registrato la tua richiesta.\n\n${QUESTION}`;

const state = (...questions: string[]): ConfirmationState => ({
  sections: [],
  editable: true,
  precision: null,
  proposal_pending: false,
  photo_questions: questions,
  window_notice: '',
});

type Input = Parameters<typeof useCardHold>[0];
/** A reply of this page that has just been written, with the card under it. */
const REPLY: Input = {
  projectId: 'chat-1',
  cardMessageId: 'a',
  replyText: ASKING,
  live: true,
  busy: false,
  answered: false,
  replyPending: false,
};

const wait = (ms = 0) => act(() => jest.advanceTimersByTimeAsync(ms));

function setup(input: Partial<Input> = {}) {
  const { wrapper, queryClient } = createQueryWrapper();
  let props: Input = { ...REPLY, ...input };
  const view = renderHook((current: Input) => useCardHold(current), { wrapper, initialProps: props });
  // Each change is kept: what is not named stays as it was.
  const update = (next: Partial<Input>) => view.rerender((props = { ...props, ...next }));
  return { ...view, update, queryClient };
}

/** The reply streams, then ends: what the chat does for every live reply. */
async function turn(input: Partial<Input> = {}) {
  const view = setup({ ...input, busy: true });
  view.update({ busy: false });
  await wait(1);
  return view;
}

function setVisibility(value: DocumentVisibilityState) {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => value });
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

const type = () =>
  act(() => {
    window.dispatchEvent(new Event('input'));
  });

beforeEach(() => {
  jest.useFakeTimers();
  getState.mockReset();
  getState.mockResolvedValue(state(QUESTION));
});

afterEach(() => {
  setVisibility('visible');
  jest.useRealTimers();
});

describe('useCardHold — the card waits for the answer', () => {
  it('holds the card while the question about the photo is open', async () => {
    const { result } = await turn();

    expect(result.current).toEqual({ held: true, reminder: [] });
  });

  it('shows it under the next reply once the client has answered, never under the old one', async () => {
    const view = await turn();

    // "non lo so": SYD answers, its reply is not in the history yet, then it is.
    view.update({ busy: true, answered: true });
    expect(view.result.current.held).toBe(true);
    view.update({ busy: false, replyPending: true });
    await wait(100);
    expect(view.result.current.held).toBe(true);
    getState.mockResolvedValue(state());
    view.update({ cardMessageId: 'b', replyText: 'Aggiornata con 3 finestre.', answered: false, replyPending: false });
    expect(view.result.current.held).toBe(true);
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it('shows it when SYD has answered something else', async () => {
    const view = await turn();

    view.update({ busy: true, answered: true });
    expect(view.result.current.held).toBe(true);
    view.update({ busy: false });
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it('does not wait forever for a reply that never reaches the history', async () => {
    const view = await turn();

    view.update({ answered: true, replyPending: true });
    await wait(5000);

    expect(view.result.current.held).toBe(false);
  });

  it('typing restarts the wait', async () => {
    const view = await turn();

    await wait(90_000);
    type();
    await wait(90_000);
    expect(view.result.current.held).toBe(true);
    await wait(30_000);

    expect(view.result.current.held).toBe(false);
  });

  it('after two minutes of silence shows the card with the question again', async () => {
    const view = await turn();

    await wait(CARD_WAIT_MS - 1000);
    expect(view.result.current.held).toBe(true);
    await wait(1000);

    expect(view.result.current).toEqual({ held: false, reminder: [QUESTION] });
    expect(getState).toHaveBeenCalledTimes(1);
  });

  it('shows the card at once for a reply read from the history', async () => {
    const view = setup({ live: false });

    expect(view.result.current.held).toBe(false);
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it('writes the open question above the card of an old reply that does not say it', async () => {
    const view = setup({ live: false, replyText: 'Ho registrato la tua richiesta.' });
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [QUESTION] });
  });

  it('shows the card when the client leaves the page', async () => {
    const view = await turn();

    setVisibility('hidden');
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it('does not start to wait on a page the client has already left', async () => {
    setVisibility('hidden');

    const view = await turn();
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it.each([['no question is open'], ['the quote is with the team']])('shows it as today when %s', async () => {
    getState.mockResolvedValue(state());

    const view = await turn();

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it('shows it when the state cannot be read', async () => {
    getState.mockRejectedValue(new Error('down'));

    const view = await turn();
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it('shows it after 5 seconds when the state is slow', async () => {
    getState.mockReturnValue(new Promise(() => {}));
    const view = await turn();

    await wait(4000);
    expect(view.result.current.held).toBe(true);
    await wait(1000);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it('shows it at once, with the question, when SYD did not repeat it', async () => {
    const view = await turn({ replyText: 'Ho registrato la tua richiesta.' });
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [QUESTION] });
  });

  it('knows the question through bold, capitals and punctuation', async () => {
    const view = await turn({ replyText: '**In camera** vedo 3 finestre — le cambiamo _tutte_ o una sola?' });

    expect(view.result.current.held).toBe(true);
  });

  it('stale data read before the end of the turn does not decide', async () => {
    const view = setup({ busy: true });
    view.queryClient.setQueryData([...CONFIRMATIONS_QUERY_KEY, 'chat-1'], state());
    await wait(1000);
    view.update({ busy: false });

    expect(view.result.current.held).toBe(true);
    await wait(1);

    expect(getState).toHaveBeenCalledTimes(1);
    expect(view.result.current.held).toBe(true);
  });

  it('a card already shown is never hidden again', async () => {
    const view = await turn();
    await wait(CARD_WAIT_MS);

    view.update({ busy: true, answered: true });
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  // "Invia richiesta" sends a signal that adds no message: the old reply then counts as written now.
  it.each([
    ['says the question', ASKING, []],
    ['does not say it', 'Ho registrato la tua richiesta.', [QUESTION]],
  ])('never hides a card read from the history, whose reply %s', async (_label, replyText, reminder) => {
    const view = setup({ live: false, replyText });
    await wait(1);

    view.update({ live: true, busy: true });
    expect(view.result.current.held).toBe(false);
    view.update({ busy: false });
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder });
  });

  it('does not write again a question the client has already read and passed over', async () => {
    const view = await turn();

    // The client says something else: SYD's next reply takes the card and does not repeat it.
    view.update({ busy: true, answered: true });
    view.update({
      cardMessageId: 'b',
      replyText: 'È già tutto nel preventivo.',
      busy: false,
      answered: false,
    });
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it('drops the question above the card once it is answered on the card', async () => {
    const view = await turn();
    await wait(CARD_WAIT_MS);

    getState.mockResolvedValue(state());
    await act(() => view.queryClient.invalidateQueries({ queryKey: CONFIRMATIONS_QUERY_KEY }));
    await wait(1);

    expect(view.result.current).toEqual({ held: false, reminder: [] });
  });

  it.each([
    ['without a card', { cardMessageId: null }],
    ['for a guest', { projectId: null }],
    ['during the turn', { busy: true }],
  ])('nothing is read %s', async (_label, input) => {
    setup(input);
    await wait(10_000);

    expect(getState).not.toHaveBeenCalled();
  });

  it('unmounting leaves no timer', async () => {
    const view = await turn();

    view.unmount();

    expect(jest.getTimerCount()).toBe(0);
  });
});
