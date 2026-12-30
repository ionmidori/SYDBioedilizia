import { useEffect, useState } from 'react';
import { collection, onSnapshot, orderBy, query, type DocumentData, type QueryDocumentSnapshot } from 'firebase/firestore';
import { getDownloadURL, ref } from 'firebase/storage';
import { db, storage } from '@/lib/firebase';
import type { MediaAsset } from '@/lib/media-utils';

interface HouseFiles {
    /** Newest first. */
    assets: MediaAsset[];
    /** The first snapshot of this chat arrived (or failed). */
    loaded: boolean;
    error: string | null;
}

const NOT_LOADED: HouseFiles = { assets: [], loaded: false, error: null };
const NO_FIRESTORE: HouseFiles = {
    assets: [],
    loaded: true,
    error: 'Non riusciamo a leggere i file della tua casa. Ricarica la pagina per riprovare.',
};

/** Buffer (60s) so signed URLs about to expire are proactively refreshed. */
const EXPIRY_BUFFER_MS = 60_000;

/** Session-scoped cache of resolved Firebase Storage download URLs keyed by storage path. */
const resolvedUrlCache = new Map<string, string>();

/**
 * Returns true when `url` is a GCS v4 signed URL whose `X-Goog-Date` + `X-Goog-Expires`
 * window has elapsed (or will elapse within 60s). Non-signed URLs (Firebase Storage
 * download tokens, emulator URLs, CDN URLs) always return false.
 */
export function isExpiredSignedUrl(url: string | null | undefined, nowMs = Date.now()): boolean {
    if (!url) return false;
    try {
        const parsed = new URL(url);
        const dateParam = parsed.searchParams.get('X-Goog-Date');
        const expiresParam = parsed.searchParams.get('X-Goog-Expires');
        if (!dateParam || !expiresParam) return false;

        // Compact ISO 8601 basic format: YYYYMMDDTHHMMSSZ
        const match = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$/.exec(dateParam);
        const expiresSeconds = Number(expiresParam);
        if (!match || !Number.isFinite(expiresSeconds)) return false;

        const [, year, month, day, hour, minute, second] = match;
        const signedAtMs = Date.UTC(
            Number(year),
            Number(month) - 1,
            Number(day),
            Number(hour),
            Number(minute),
            Number(second),
        );
        return signedAtMs + expiresSeconds * 1000 <= nowMs + EXPIRY_BUFFER_MS;
    } catch {
        return false;
    }
}

/**
 * Extracts the bucket-relative storage path from Firestore file metadata, falling back
 * to parsing a `storage.googleapis.com/<bucket>/<path>` URL when `metadata.storage_path`
 * is absent on legacy documents.
 */
export function extractStoragePath(data: DocumentData): string | null {
    const metaPath = data.metadata?.storage_path;
    if (typeof metaPath === 'string' && metaPath.trim().length > 0) {
        return metaPath.trim();
    }
    if (typeof data.url === 'string') {
        try {
            const parsed = new URL(data.url);
            if (parsed.hostname === 'storage.googleapis.com') {
                const parts = parsed.pathname.replace(/^\/+/, '').split('/');
                if (parts.length >= 2) {
                    return decodeURIComponent(parts.slice(1).join('/'));
                }
            }
            if (parsed.hostname === 'firebasestorage.googleapis.com') {
                const parts = parsed.pathname.replace(/^\/+/, '').split('/');
                if (parts.length >= 5 && parts[0] === 'v0' && parts[1] === 'b' && parts[3] === 'o') {
                    return decodeURIComponent(parts.slice(4).join('/'));
                }
            }
        } catch {
            return null;
        }
    }
    return null;
}

function toAsset(chatId: string, snap: QueryDocumentSnapshot<DocumentData>): MediaAsset {
    const data = snap.data();
    const uploadedAt: Date = data.uploadedAt?.toDate?.() ?? new Date();
    const storagePath = extractStoragePath(data);
    const cachedUrl = storagePath ? resolvedUrlCache.get(storagePath) : undefined;
    const rawUrl = typeof data.url === 'string' ? data.url : '';
    const url = cachedUrl ?? rawUrl;
    const isVisual = data.type === 'image' || data.type === 'render';

    return {
        id: snap.id,
        type: data.type === 'document' ? 'quote' : data.type,
        url,
        thumbnail: isVisual ? url : undefined,
        title: data.name,
        createdAt: uploadedAt,
        timestamp: uploadedAt,
        metadata: {
            size: data.size,
            uploadedBy: data.uploadedBy,
            projectId: chatId,
            roomId: typeof data.roomId === 'string' ? data.roomId : null,
        },
    };
}

/**
 * The media of the house, live: every file of the user's chat — photos and
 * videos sent in the chat, renders, uploads from the dashboard — each with its
 * room (`projects/{chatId}/files`).
 *
 * Expired GCS v4 signed URLs (1h for chat uploads, 7d for renders) are refreshed
 * transparently via Firebase Storage `getDownloadURL` using `metadata.storage_path`
 * (authorized by `storage.rules` for the authenticated project owner).
 *
 * ADR-001: documented onSnapshot exception. The data is the user's own and
 * read-only here; every write goes through the backend.
 * See: docs/adr/ADR-001-realtime-onSnapshot-vs-SSE.md
 */
export function useHouseFiles(chatId: string | null): HouseFiles {
    const [state, setState] = useState<HouseFiles & { chatId: string | null }>({ ...NOT_LOADED, chatId: null });

    useEffect(() => {
        if (!chatId || !db) return;
        let cancelled = false;
        const files = query(collection(db, 'projects', chatId, 'files'), orderBy('uploadedAt', 'desc'));
        const unsubscribe = onSnapshot(
            files,
            (snapshot) => {
                const initialAssets = snapshot.docs.map((snap) => toAsset(chatId, snap));
                setState({
                    chatId,
                    loaded: true,
                    error: null,
                    assets: initialAssets,
                });

                if (!storage) return;
                const storageInstance = storage;

                // Identify expired signed URLs that have a storage_path and are not cached yet.
                const staleEntries = snapshot.docs
                    .map((snap) => {
                        const data = snap.data();
                        const storagePath = extractStoragePath(data);
                        const rawUrl = typeof data.url === 'string' ? data.url : '';
                        if (!storagePath || resolvedUrlCache.has(storagePath)) return null;
                        if (!isExpiredSignedUrl(rawUrl)) return null;
                        return { id: snap.id, storagePath };
                    })
                    .filter((entry): entry is { id: string; storagePath: string } => entry !== null);

                if (staleEntries.length === 0) return;

                void Promise.all(
                    staleEntries.map(async ({ id, storagePath }) => {
                        try {
                            const freshUrl = await getDownloadURL(ref(storageInstance, storagePath));
                            resolvedUrlCache.set(storagePath, freshUrl);
                            return { id, freshUrl };
                        } catch {
                            return null;
                        }
                    }),
                ).then((results) => {
                    if (cancelled) return;
                    const updates = new Map<string, string>();
                    for (const result of results) {
                        if (result) updates.set(result.id, result.freshUrl);
                    }
                    if (updates.size === 0) return;

                    setState((prev) => {
                        if (prev.chatId !== chatId) return prev;
                        return {
                            ...prev,
                            assets: prev.assets.map((asset) => {
                                const freshUrl = updates.get(asset.id);
                                if (!freshUrl) return asset;
                                const isVisual = asset.type === 'image' || asset.type === 'render';
                                return {
                                    ...asset,
                                    url: freshUrl,
                                    thumbnail: isVisual ? freshUrl : asset.thumbnail,
                                };
                            }),
                        };
                    });
                });
            },
            (error) => {
                console.error('[useHouseFiles] onSnapshot error:', error.code, error.message);
                setState({
                    chatId,
                    loaded: true,
                    assets: [],
                    error: error.code === 'permission-denied'
                        ? 'Non hai i permessi per vedere i file della tua casa.'
                        : 'Errore durante l\'aggiornamento dei file in tempo reale.',
                });
            },
        );
        return () => {
            cancelled = true;
            unsubscribe();
        };
    }, [chatId]);

    if (!chatId) return NOT_LOADED;
    if (!db) return NO_FIRESTORE;
    if (state.chatId !== chatId) return NOT_LOADED;
    return { assets: state.assets, loaded: state.loaded, error: state.error };
}
