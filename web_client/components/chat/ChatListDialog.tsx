"use client";

import { useState } from 'react';
import { ChevronRight, Loader2 } from 'lucide-react';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { useRestoreOpenerFocus } from '@/hooks/use-restore-opener-focus';
import { useUserChats } from '@/hooks/use-user-chat';
import { describeApiError } from '@/lib/api-client';
import { getQuoteStatusMeta } from '@/lib/house-readiness';
import type { UserChatListItem } from '@/types/user-chat';

export interface ChatListDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    /** The chat on screen: the one in use, unless another device moved on meanwhile. */
    currentChatId: string | null;
    onOpenChat: (chatId: string) => Promise<void>;
}

function formatDay(iso: string): string {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleDateString('it-IT', { day: 'numeric', month: 'short', year: 'numeric' });
}

function ChatRow({ chat, isCurrent, isOpening, disabled, onOpen }: {
    chat: UserChatListItem;
    isCurrent: boolean;
    isOpening: boolean;
    disabled: boolean;
    onOpen: () => void;
}) {
    const isDeleted = chat.quote_status === 'deleted';
    const status = chat.quote_status && !isDeleted ? getQuoteStatusMeta(chat.quote_status) : null;
    const day = formatDay(chat.updated_at);
    return (
        <li>
            <button
                type="button"
                onClick={onOpen}
                disabled={disabled || isCurrent || isDeleted}
                aria-current={isCurrent ? 'true' : undefined}
                aria-busy={isOpening}
                className="flex w-full min-h-14 items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-colors hover:bg-surface-muted disabled:cursor-default disabled:hover:bg-transparent aria-[current=true]:bg-primary-subtle touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
            >
                <span className="min-w-0 flex-1 space-y-0.5">
                    <span className="block truncate text-sm font-medium text-ink">{chat.title}</span>
                    <span className="block text-xs text-ink-muted tabular-nums">
                        {[day, chat.quote_number].filter(Boolean).join(' · ')}
                        {isDeleted && ' · preventivo eliminato, non si può riaprire'}
                    </span>
                </span>
                {status && <StatusBadge tone={status.tone}>{status.label}</StatusBadge>}
                {isCurrent ? (
                    <span className="shrink-0 text-xs font-semibold text-primary-ink">Aperta</span>
                ) : isOpening ? (
                    <Loader2 className="h-4 w-4 shrink-0 animate-spin text-ink-muted" aria-hidden="true" />
                ) : isDeleted ? null : (
                    <ChevronRight className="h-4 w-4 shrink-0 text-ink-subtle" aria-hidden="true" />
                )}
            </button>
        </li>
    );
}

/** The user's chats, latest first: one click goes back to one, with its rooms, photos and quote. */
export function ChatListDialog({ open, onOpenChange, currentChatId, onOpenChat }: ChatListDialogProps) {
    const { data: chats, error, isPending, refetch } = useUserChats(open);
    const [openingId, setOpeningId] = useState<string | null>(null);
    const [openError, setOpenError] = useState<string | null>(null);
    useRestoreOpenerFocus(open);

    const handleOpenChange = (next: boolean) => {
        if (openingId !== null) return;
        setOpenError(null);
        onOpenChange(next);
    };

    const handleOpen = async (chatId: string) => {
        setOpeningId(chatId);
        setOpenError(null);
        try {
            await onOpenChat(chatId);
            onOpenChange(false);
        } catch (err: unknown) {
            setOpenError(describeApiError(err));
        } finally {
            setOpeningId(null);
        }
    };

    return (
        <Dialog open={open} onOpenChange={handleOpenChange}>
            <DialogContent
                className="sm:max-w-md bg-surface border-line text-ink rounded-2xl"
                onCloseAutoFocus={(e) => e.preventDefault()}
            >
                <DialogHeader>
                    <DialogTitle>Le tue chat</DialogTitle>
                    <DialogDescription>
                        Ogni chat ha le sue stanze, le sue foto e il suo preventivo. Aprine una per continuare da dove eri.
                    </DialogDescription>
                </DialogHeader>

                {openError && (
                    <p role="alert" className="rounded-xl border border-danger/30 bg-danger-subtle px-3 py-2.5 text-sm text-danger-ink">
                        {openError}
                    </p>
                )}

                {error ? (
                    <div role="alert" className="space-y-2 text-sm text-danger-ink">
                        <p>{describeApiError(error)}</p>
                        <button
                            type="button"
                            onClick={() => void refetch()}
                            className="min-h-11 rounded-xl px-3 font-medium underline focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                        >
                            Riprova
                        </button>
                    </div>
                ) : isPending ? (
                    <div className="space-y-2" aria-busy="true" aria-label="Carico le tue chat">
                        <Skeleton className="h-14 w-full rounded-xl" />
                        <Skeleton className="h-14 w-full rounded-xl" />
                    </div>
                ) : (
                    <ul className="-mx-1 max-h-[60vh] space-y-1 overflow-y-auto p-1">
                        {chats.map((chat) => (
                            <ChatRow
                                key={chat.chat_id}
                                chat={chat}
                                // In pause because of another device: its row opens it again.
                                isCurrent={chat.chat_id === currentChatId && chat.active}
                                isOpening={openingId === chat.chat_id}
                                disabled={openingId !== null}
                                onOpen={() => void handleOpen(chat.chat_id)}
                            />
                        ))}
                    </ul>
                )}
            </DialogContent>
        </Dialog>
    );
}
