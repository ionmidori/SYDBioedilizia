'use client';

import { useCallback, useState } from 'react';

export type DossierSectionKey =
  | 'request'
  | 'media'
  | 'chat'
  | 'items'
  | 'proposal'
  | 'totals'
  | 'client'
  | 'revisions'
  | 'deliveries';

export interface DossierOutlineState {
  openSections: ReadonlySet<DossierSectionKey>;
  openRooms: ReadonlySet<string>;
  openItems: ReadonlySet<number>;
  isSectionOpen: (key: DossierSectionKey) => boolean;
  setSectionOpen: (key: DossierSectionKey, open: boolean) => void;
  isRoomOpen: (roomId: string) => boolean;
  setRoomOpen: (roomId: string, open: boolean) => void;
  isItemOpen: (index: number) => boolean;
  setItemOpen: (index: number, open: boolean) => void;
  allExpanded: boolean;
  expandAll: (
    sectionKeys: readonly DossierSectionKey[],
    roomIds: readonly string[],
    itemCount: number,
  ) => void;
  collapseAll: () => void;
  revealItem: (index: number, roomId?: string | null) => void;
  revealItems: (indices: readonly number[], roomIds: readonly string[]) => void;
}

function toggleSetValue<T>(prev: ReadonlySet<T>, value: T, open: boolean): Set<T> {
  const next = new Set(prev);
  if (open) {
    next.add(value);
  } else {
    next.delete(value);
  }
  return next;
}

export function useDossierOutline(totalSectionCount: number): DossierOutlineState {
  const [openSections, setOpenSections] = useState<ReadonlySet<DossierSectionKey>>(
    () => new Set<DossierSectionKey>(),
  );
  const [openRooms, setOpenRooms] = useState<ReadonlySet<string>>(
    () => new Set<string>(),
  );
  const [openItems, setOpenItems] = useState<ReadonlySet<number>>(
    () => new Set<number>(),
  );

  const isSectionOpen = useCallback(
    (key: DossierSectionKey) => openSections.has(key),
    [openSections],
  );

  const setSectionOpen = useCallback((key: DossierSectionKey, open: boolean) => {
    setOpenSections((prev) => toggleSetValue(prev, key, open));
  }, []);

  const isRoomOpen = useCallback(
    (roomId: string) => openRooms.has(roomId),
    [openRooms],
  );

  const setRoomOpen = useCallback((roomId: string, open: boolean) => {
    setOpenRooms((prev) => toggleSetValue(prev, roomId, open));
  }, []);

  const isItemOpen = useCallback(
    (index: number) => openItems.has(index),
    [openItems],
  );

  const setItemOpen = useCallback((index: number, open: boolean) => {
    setOpenItems((prev) => toggleSetValue(prev, index, open));
  }, []);

  const expandAll = useCallback(
    (
      sectionKeys: readonly DossierSectionKey[],
      roomIds: readonly string[],
      itemCount: number,
    ) => {
      setOpenSections(new Set(sectionKeys));
      setOpenRooms(new Set(roomIds));
      const items = new Set<number>();
      for (let i = 0; i < itemCount; i += 1) {
        items.add(i);
      }
      setOpenItems(items);
    },
    [],
  );

  const collapseAll = useCallback(() => {
    setOpenSections(new Set());
    setOpenRooms(new Set());
    setOpenItems(new Set());
  }, []);

  const revealItem = useCallback((index: number, roomId?: string | null) => {
    setOpenSections((prev) => toggleSetValue(prev, 'items', true));
    if (roomId) {
      setOpenRooms((prev) => toggleSetValue(prev, roomId, true));
    }
    setOpenItems((prev) => toggleSetValue(prev, index, true));
  }, []);

  const revealItems = useCallback(
    (indices: readonly number[], roomIds: readonly string[]) => {
      setOpenSections((prev) => toggleSetValue(prev, 'items', true));
      if (roomIds.length > 0) {
        setOpenRooms((prev) => {
          const next = new Set(prev);
          for (const id of roomIds) {
            if (id) next.add(id);
          }
          return next;
        });
      }
      if (indices.length > 0) {
        setOpenItems((prev) => {
          const next = new Set(prev);
          for (const idx of indices) {
            next.add(idx);
          }
          return next;
        });
      }
    },
    [],
  );

  const allExpanded =
    totalSectionCount > 0 && openSections.size >= totalSectionCount;

  return {
    openSections,
    openRooms,
    openItems,
    isSectionOpen,
    setSectionOpen,
    isRoomOpen,
    setRoomOpen,
    isItemOpen,
    setItemOpen,
    allExpanded,
    expandAll,
    collapseAll,
    revealItem,
    revealItems,
  };
}
