'use client';

import { useSyncExternalStore } from 'react';

/**
 * Which room sheet is open, in the URL: `?scheda=<room_id>` (card-recap flow, PR C, decision D3).
 * A link opens the sheet directly, and on mobile the Back button closes it.
 *
 * The native History API, which the Next App Router keeps in sync with its own state: opening
 * pushes an entry (so Back closes the sheet), closing goes back over it, or replaces the URL when
 * the sheet came with the page (a shared link: Back must not leave the page). Plain functions, no
 * router hook: the summary card under a chat message opens a sheet without subscribing to anything.
 */
export const ROOM_SHEET_PARAM = 'scheda';

// Fired after our own push/replace: `popstate` covers only Back and Forward.
const CHANGE_EVENT = 'syd:room-sheet';
// The entry on screen was pushed by openRoomSheet: closing goes back over it.
let pushedHere = false;

function urlWith(roomId: string | null): string {
  const url = new URL(window.location.href);
  if (roomId === null) url.searchParams.delete(ROOM_SHEET_PARAM);
  else url.searchParams.set(ROOM_SHEET_PARAM, roomId);
  return `${url.pathname}${url.search}${url.hash}`;
}

function current(): string | null {
  return new URLSearchParams(window.location.search).get(ROOM_SHEET_PARAM);
}

function notify() {
  window.dispatchEvent(new Event(CHANGE_EVENT));
}

/** Opens the sheet of `roomId`; another sheet already open is replaced (one Back closes it). */
export function openRoomSheet(roomId: string): void {
  if (current() === roomId) return;
  if (current() === null) {
    window.history.pushState(window.history.state, '', urlWith(roomId));
    pushedHere = true;
  } else {
    window.history.replaceState(window.history.state, '', urlWith(roomId));
  }
  notify();
}

/** Closes the open sheet. */
export function closeRoomSheet(): void {
  if (current() === null) return;
  if (pushedHere) {
    // popstate clears the flag and tells the subscribers.
    window.history.back();
    return;
  }
  window.history.replaceState(window.history.state, '', urlWith(null));
  notify();
}

function subscribe(callback: () => void): () => void {
  const onPop = () => {
    pushedHere = false;
    callback();
  };
  window.addEventListener('popstate', onPop);
  window.addEventListener(CHANGE_EVENT, callback);
  return () => {
    window.removeEventListener('popstate', onPop);
    window.removeEventListener(CHANGE_EVENT, callback);
  };
}

/** The room id in `?scheda=`, or null; not checked against the project's rooms (the caller does it). */
export function useRoomSheetParam(): string | null {
  return useSyncExternalStore(subscribe, current, () => null);
}
