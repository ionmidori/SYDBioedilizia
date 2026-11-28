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
});
