import { act, renderHook, waitFor } from '@testing-library/react';
import { closeRoomSheet, openRoomSheet, useRoomSheetParam } from '../room-sheet-url';

const param = () => new URLSearchParams(window.location.search).get('scheda');

beforeEach(() => {
  window.history.replaceState(null, '', '/dashboard?tab=chat');
});

describe('room sheet in the URL (?scheda=)', () => {
  it('opening writes the room id and keeps the other params', () => {
    const { result } = renderHook(() => useRoomSheetParam());
    expect(result.current).toBeNull();

    act(() => openRoomSheet('bagno1'));

    expect(result.current).toBe('bagno1');
    expect(param()).toBe('bagno1');
    expect(new URLSearchParams(window.location.search).get('tab')).toBe('chat');
  });

  it('closing takes the param away (Back goes where it was)', async () => {
    const { result } = renderHook(() => useRoomSheetParam());
    const before = window.history.length;
    act(() => openRoomSheet('bagno1'));
    expect(window.history.length).toBe(before + 1);

    act(() => closeRoomSheet());

    await waitFor(() => expect(result.current).toBeNull());
    expect(param()).toBeNull();
  });

  it('the Back button closes it', async () => {
    const { result } = renderHook(() => useRoomSheetParam());
    act(() => openRoomSheet('bagno1'));

    act(() => window.history.back());

    await waitFor(() => expect(result.current).toBeNull());
  });

  it('a link opened directly closes without leaving the page', () => {
    window.history.replaceState(null, '', '/dashboard?scheda=bagno1');
    const { result } = renderHook(() => useRoomSheetParam());
    expect(result.current).toBe('bagno1');
    const before = window.history.length;

    act(() => closeRoomSheet());

    expect(result.current).toBeNull();
    expect(window.location.pathname).toBe('/dashboard');
    expect(window.history.length).toBe(before);
  });

  it('opening another room while one is open replaces it (one Back closes)', () => {
    const { result } = renderHook(() => useRoomSheetParam());
    act(() => openRoomSheet('bagno1'));
    const before = window.history.length;

    act(() => openRoomSheet('cucina1'));

    expect(result.current).toBe('cucina1');
    expect(window.history.length).toBe(before);
  });

  it('after Back then Forward, closing still goes back (no dead Back press)', async () => {
    const { result } = renderHook(() => useRoomSheetParam());
    act(() => openRoomSheet('bagno1'));
    act(() => closeRoomSheet());
    await waitFor(() => expect(result.current).toBeNull());
    act(() => window.history.forward());
    await waitFor(() => expect(result.current).toBe('bagno1'));

    act(() => closeRoomSheet());
    await waitFor(() => expect(result.current).toBeNull());

    // Back over the sheet's entry, not a copy of it: Forward still reopens the sheet.
    act(() => window.history.forward());
    await waitFor(() => expect(result.current).toBe('bagno1'));
  });

  it('never hands the Next router its own history state back (it would skip syncing the URL)', () => {
    window.history.replaceState({ __NA: true, __PRIVATE_NEXTJS_INTERNALS_TREE: {} }, '', '/dashboard');
    const push = jest.spyOn(window.history, 'pushState');
    const replace = jest.spyOn(window.history, 'replaceState');

    act(() => openRoomSheet('bagno1'));
    act(() => openRoomSheet('cucina1'));

    for (const [state] of [...push.mock.calls, ...replace.mock.calls]) {
      expect(state).not.toHaveProperty('__NA');
    }
    push.mockRestore();
    replace.mockRestore();
  });
});
