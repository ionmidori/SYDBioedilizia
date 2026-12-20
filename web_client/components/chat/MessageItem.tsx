"use client";

import React, { useMemo } from 'react';
import { motion, Variants } from 'framer-motion';
import { User, Calculator, ImagePlus, Layers, Building2, ArrowRight, FileText, type LucideIcon } from 'lucide-react';
import { type Components } from 'react-markdown';
import ArchitectAvatar from '@/components/ArchitectAvatar';
import { ImagePreview } from '@/components/chat/ImagePreview';
import { isRenderError, ToolStatus } from '@/components/chat/ToolStatus';
import { LoginRequest } from '@/components/chat/tools/LoginRequest';
import { cn } from '@/lib/utils';
import { useAuth } from '@/hooks/useAuth';
import { MessageFeedback } from '@/components/chat/MessageFeedback';
import Link from 'next/link';
import Image from 'next/image';

import { Message } from '@/types/chat';
import { getVisibleText, stripDuplicateImages } from '@/lib/chat/message-text';
import { resolveToolInvocations } from '@/lib/chat/tool-invocations';
import { ConfirmationCard } from '@/components/confirmations/ConfirmationCard';
import { openRoomSheet } from '@/lib/room-sheet-url';
import { CARD_CONFIRMED_EVENT, PROPOSAL_SENT_EVENT, QUOTE_SENT_EVENT, type ChatEvent } from '@/lib/chat/hidden-message';
import { useSmoothText } from '@/hooks/useSmoothText';
import { MemoizedMarkdown, safeUrlTransform, type UrlTransform } from '@/components/chat/MemoizedMarkdown';
import { ContactActions } from '@/components/chat/ContactActions';
import { ReplyLink } from '@/components/chat/ReplyLink';
import { useCompanyIdentity } from '@/components/providers/CompanyIdentityProvider';
import { isProjectMediaUrl } from '@/lib/security/media-sources';
import { contactRules, mentionsCompanyContact, remarkCompanyLinks } from '@/lib/chat/company-links';

/** Backend tool that asks a guest to sign in (backend_python/src/adk/tools.py). */
const LOGIN_TOOL = 'request_login';

function extractDocumentName(docUrl: string): string {
    const rawSegment = docUrl.split('?')[0].split('/').pop() || 'Documento.pdf';
    try {
        return decodeURIComponent(rawSegment) || 'Documento.pdf';
    } catch {
        return rawSegment || 'Documento.pdf';
    }
}

interface MessageItemProps {
    message: Message;
    sessionId?: string; // made optional
    onImageClick: (imageUrl: string) => void;
    /** Optional callback for interactive quick-start actions on the welcome message. */
    onQuickPrompt?: (prompt: string) => void;
    /**
     * Firestore-history version of this message (same id), resolved once by
     * ChatMessages. Passed as a prop instead of reading the chat context here:
     * the context changes on every streamed token, which re-rendered every
     * message of the conversation and defeated React.memo.
     */
    historyMessage?: Message;
    /** True for a reply streamed live in this tab: its text is revealed progressively. */
    animate?: boolean;
    /**
     * Draw the confirmation card under this reply (Phase 140): ChatMessages passes true for the last
     * reply that prepared the quote. A boolean, so React.memo still skips messages that did not change.
     */
    showConfirmations?: boolean;
    /**
     * A signal of the card (the last confirmation saved, or the request sent with "Invia richiesta"):
     * the chat restarts the agent by itself. A stable function (useCallback), so React.memo still
     * skips messages that did not change.
     */
    onCardSignal?: (event: ChatEvent) => void;
}

interface WelcomeQuickAction {
    icon: LucideIcon;
    title: string;
    subtitle?: string;
    prompt: string;
}

const WELCOME_QUICK_ACTIONS: readonly WelcomeQuickAction[] = [
    {
        icon: Calculator,
        title: 'Voglio fare un preventivo',
        prompt: 'Voglio fare un preventivo',
    },
    {
        icon: ImagePlus,
        title: 'Voglio fare un rendering',
        prompt: 'Voglio fare un rendering',
    },
    {
        icon: Layers,
        title: 'Materiali e design',
        subtitle: 'Chiedi consigli su finiture e soluzioni',
        prompt: 'Vorrei consigli su materiali e design per la ristrutturazione',
    },
    {
        icon: Building2,
        title: 'Informazioni generali sulla società',
        subtitle: 'Chi siamo, lavorazioni, zone e contatti',
        prompt: 'Vorrei informazioni generali sulla società (chi siete, cosa fate, zone servite e come contattarvi)',
    },
];

/**
 * Single message item component
 * Handles rendering of one chat message with its avatar, content, and attachments
 * ✅ Memoized to prevent unnecessary re-renders
 */
export const MessageItem = React.memo<MessageItemProps>(({ message, sessionId, onImageClick, onQuickPrompt, historyMessage, animate = false, showConfirmations = false, onCardSignal }) => {
    const { user } = useAuth();
    const identity = useCompanyIdentity();
    // Vercel AI SDK strips custom fields like "rating" from the messages array during internal state updates.
    // To ensure the thumbs up/down state persists across reloads, we use the raw message from Firestore history.
    const originalMessage = historyMessage;
    const resolvedRating = originalMessage?.rating ?? message.rating ?? 0;

    // Helper: Extract text from both old (content) and new (parts[]) formats
    const getMessageText = (msg: Message): string => {
        if (msg.parts && Array.isArray(msg.parts)) {
            // Honors a `data-redact` retraction sent by the output guardrails.
            return getVisibleText(msg.parts as { type: string; text?: unknown; data?: unknown }[]);
        }
        if (typeof msg.content === 'string') return msg.content;
        return JSON.stringify(msg.content || '');
    };

    const text = getMessageText(message);
    // The AI SDK v7 keeps assistant message state text-only — transient tool
    // results are NOT added to message.parts, and the SDK strips custom fields
    // like `toolInvocations` (same reason `rating` is re-resolved from history
    // above). So when the live SDK message carries no tool data, fall back to the
    // Firestore-history version, where useChatHistory's smart-merge has already
    // linked each tool result (e.g. a render's `imageUrl`) to its assistant turn.
    const toolInvocations = resolveToolInvocations(message, originalMessage);

    // Helper: Convert custom backend image syntax to Markdown
    // SECURITY: only files of this project's buckets (lib/security/media-sources.ts).
    const formatMessageText = (rawText: string): string => {
        if (!rawText) return '';
        return rawText.replace(
            /\[(?:Immagine|Video) allegat[oa]:\s*(https?:\/\/[^\]]+)\]/gi,
            (_match, url: string) => {
                return isProjectMediaUrl(url) ? `\n![Immagine allegata](${url})\n` : '';
            }
        );
    };

    // Live replies are revealed progressively (useSmoothText); visibility
    // decisions below still use the full text.
    const displayText = useSmoothText(text, animate);
    // Images the tools already show (ToolStatus renders `imageUrl`): the same
    // image repeated by the model in its markdown would appear twice.
    const toolImageUrls = toolInvocations.flatMap((tool) => {
        let result: unknown = tool.result ?? (tool as { output?: unknown }).output;
        if (typeof result === 'string') {
            try { result = JSON.parse(result); } catch { return []; }
        }
        const url = (result as { imageUrl?: unknown } | null | undefined)?.imageUrl;
        return typeof url === 'string' ? [url] : [];
    });
    const formattedText = stripDuplicateImages(formatMessageText(displayText), toolImageUrls);

    // ✅ Memoize ReactMarkdown components to prevent re-creation on every render
    const markdownComponents = useMemo<Components>(() => ({
        a: ReplyLink,
        // SECURITY (SYD-SEC-09): an image the model writes is loaded by the browser on its own,
        // so its URL could carry chat data to a server someone else logs (prompt injection).
        // Only files of this project's buckets are shown; the CSP enforces the same.
        img: ({ src, alt }) => typeof src === 'string' && isProjectMediaUrl(src) ? (
            <ImagePreview
                src={String(src)}
                alt={String(alt || 'Generated image')}
                onClick={onImageClick}
            />
        ) : null
    }), [onImageClick]);

    // The company contacts the assistant writes become links (tel:, mailto:) by code, from the
    // company info; what the user writes is never linked. Stable references: a new plugin array
    // would re-render every finished block of a streaming reply.
    const isAssistant = message.role === 'assistant';
    const rules = useMemo(() => (identity && isAssistant ? contactRules(identity) : []), [identity, isAssistant]);
    const remarkPlugins = useMemo(() => (rules.length > 0 ? [remarkCompanyLinks(rules)] : undefined), [rules]);
    // A `tel:` link survives only when it is a company number: never one the model wrote itself
    // (e.g. after a prompt injection). Every other URL goes through the usual safe filter.
    const urlTransform = useMemo<UrlTransform>(() => {
        const companyLinks = new Set(rules.map((rule) => rule.href));
        return (url) => (companyLinks.has(url) ? url : safeUrlTransform(url));
    }, [rules]);
    // The visible text decides: this component cannot know when the reply is complete without
    // subscribing to the chat context (which re-renders every message on every token).
    const showContactActions = useMemo(() => mentionsCompanyContact(formattedText, rules), [formattedText, rules]);

    // Entry/exit only: no `scale` and no `layout` animation. A layout (FLIP)
    // animation scales the element between old and new size on every height
    // change, so a streaming reply looked squashed and then stretched.
    const variants: Variants = {
        hidden: { opacity: 0, y: 15 },
        visible: {
            opacity: 1,
            y: 0,
            transition: {
                duration: 0.45,
                ease: [0.23, 1, 0.32, 1] // Skill: animating-ui-interactions Custom Luxury Ease
            }
        },
        exit: {
            opacity: 0,
            transition: { duration: 0.2 }
        }
    };

    // Hide internal 'tool' and 'data' messages
    if (message.role === 'tool' || message.role === 'data') {
        return null;
    }

    // NOTE: the "thinking" state is NOT rendered here. An empty assistant
    // placeholder simply renders nothing; ChatMessages owns the single
    // ThinkingIndicator, driven by isLoading. Rendering one here too showed the
    // user two rotating status lines at once, and left one on screen after the
    // turn had finished (isLoading false, placeholder still empty).

    // One login card per message: in a turn more than one agent may ask for the
    // login. None once the user has signed in (old messages keep their calls).
    const isSignedIn = !!user && !user.isAnonymous;
    // The card works on the project of the chat: a guest's project id is an access token and the backend refuses guests.
    const showCard = showConfirmations && isSignedIn && !!sessionId;
    const loginCardIndex = isSignedIn ? -1 : toolInvocations.findIndex(tool => tool.toolName === LOGIN_TOOL);
    const showLoginCard = loginCardIndex !== -1;

    // Check if tools have any visual output (Loading state OR Result with Image/Error OR Widgets)
    const hasVisibleTools = showLoginCard || toolInvocations.some(tool => {
        if (tool.toolName === LOGIN_TOOL) return false; // drawn once, above

        // 🧠 Thinking State: Only visible while "calling" (thinking).
        // Once done, it disappears (state='result' returns false), preventing empty bubble.
        if (tool.toolName === 'processing_request') {
            return tool.state === 'call';
        }

        if (tool.state === 'call') return true; // Loading of other tools is always visible

        const result = (tool.result || (tool as { output?: unknown }).output) as { imageUrl?: string; error?: string; status?: string } | string | null | undefined;

        // Only results with images/gallery or a failed render are visible in ToolStatus
        // Text results (like pricing) return null in ToolStatus, so we hide the bubble to avoid empty padding.
        if (tool.toolName === 'show_project_gallery') return true;
        
        let parsedResult: unknown = result;
        if (typeof result === 'string') {
            try {
                parsedResult = JSON.parse(result);
            } catch {
                // Ignore parse errors, treat as string
            }
        }

        if (parsedResult && typeof parsedResult === 'object') {
            const typed = parsedResult as Record<string, unknown>;
            return !!typed.imageUrl || isRenderError(tool.toolName, typed);
        }
        return false;
    });

    // Determine if the bubble (AND the entire row) should be visible
    const hasDocumentAttachments =
        (message.attachments?.documents && message.attachments.documents.length > 0) ||
        (message.parts as { type: string; mediaType?: string }[] | undefined)?.some(
            (p) => p.type === 'file' && p.mediaType === 'application/pdf'
        );
    const shouldShow =
        (text && text.trim().length > 0) ||
        hasVisibleTools ||
        (message.attachments?.images && message.attachments.images.length > 0) || // User images
        !!hasDocumentAttachments;

    if (!shouldShow) return null;

    return (
        <motion.div
            variants={variants}
            initial="hidden"
            animate="visible"
            exit="exit"
            // E2E hooks: the message id is load-bearing for the id-stability test
            // (it must survive the Firestore round-trip on reload — see #125/#127/#128).
            data-testid="chat-message"
            data-message-id={message.id}
            data-message-role={message.role}
            className={cn(
                "flex gap-2.5 max-w-[92%] group/msg",
                message.role === 'user' ? "ml-auto flex-row-reverse" : "items-start"
            )}
        >
            {/* Avatar */}
            {message.role === 'user' ? (
                <Link
                    href="/dashboard/profile"
                    className="w-8 h-8 rounded-full flex items-center justify-center shrink-0 border mt-0.5 transition-transform hover:scale-110 active:scale-95 group overflow-hidden relative"
                    title="Impostazioni Profilo"
                >
                    {user?.photoURL ? (
                        <Image
                            src={user.photoURL}
                            alt={user.displayName || "User"}
                            fill
                            sizes="32px"
                            priority
                            // Avatar: no optimizer (old Google photo URLs match no remotePattern).
                            unoptimized
                            className="object-cover"
                        />
                    ) : (
                        <div className="w-full h-full flex items-center justify-center bg-primary border-primary text-on-primary shadow-sm">
                            <User className="w-4 h-4" />
                        </div>
                    )}
                </Link>
            ) : (
                <ArchitectAvatar className="w-8 h-8 mt-0.5 shrink-0" />
            )}

            {/* Message Content Stack (Split Bubbles for User) */}
            <div className={cn("flex flex-col gap-1.5 min-w-0 font-light", message.role === 'user' ? "items-end" : "items-start")}>

                {/* 1. User Images Bubble (Visual Only) */}
                {message.role === 'user' && (() => {
                    // AI SDK v7: images live in message.parts as FileUIPart (type: 'file')
                    // Fallback: legacy message.attachments.images (Firestore history)
                    const filePartUrls = (message.parts as { type: string; url?: string; mediaType?: string }[] | undefined)
                        ?.filter((p) => p.type === 'file' && typeof p.url === 'string' && p.mediaType?.startsWith('image/'))
                        .map((p) => p.url as string) ?? [];
                    const imageUrls = filePartUrls.length > 0
                        ? filePartUrls
                        : (message.attachments?.images ?? []);
                    if (imageUrls.length === 0) return null;
                    return (
                        <div className="flex flex-wrap gap-2 justify-end">
                            {imageUrls.map((imageUrl, imgIdx) => (
                                <div key={imgIdx} className="overflow-hidden rounded-2xl shadow-sm border border-line max-w-[200px]">
                                    <ImagePreview
                                        src={imageUrl}
                                        alt="Uploaded image"
                                        onClick={onImageClick}
                                        className="w-full h-auto object-cover hover:scale-105 transition-transform duration-500"
                                    />
                                </div>
                            ))}
                        </div>
                    );
                })()}

                {/* 1b. User PDF Documents Bubble */}
                {message.role === 'user' && (() => {
                    const pdfParts = (message.parts as { type: string; url?: string; mediaType?: string; filename?: string }[] | undefined)
                        ?.filter((p) => p.type === 'file' && typeof p.url === 'string' && p.mediaType === 'application/pdf')
                        .map((p) => ({ url: p.url as string, filename: p.filename })) ?? [];
                    const documentEntries = pdfParts.length > 0
                        ? pdfParts
                        : (message.attachments?.documents ?? []).map((url) => ({ url, filename: undefined }));
                    const safeDocumentEntries = documentEntries
                        .map(({ url, filename }) => ({ url, filename, safeHref: safeUrlTransform(url) }))
                        .filter((entry) => entry.safeHref.length > 0);
                    if (safeDocumentEntries.length === 0) return null;
                    return (
                        <div className="flex flex-wrap gap-2 justify-end" data-testid="message-documents">
                            {safeDocumentEntries.map(({ url, filename, safeHref }, docIdx) => (
                                <a
                                    key={docIdx}
                                    href={safeHref}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="inline-flex items-center gap-2 px-3 py-2 rounded-xl border border-line bg-surface text-ink text-xs font-medium shadow-sm hover:border-primary/50 transition-colors"
                                >
                                    <FileText className="w-4 h-4 text-primary-ink shrink-0" aria-hidden="true" />
                                    <span className="max-w-[180px] truncate">{filename || extractDocumentName(url)}</span>
                                </a>
                            ))}
                        </div>
                    );
                })()}

                {/* 2. Main Text Bubble */}
                {shouldShow && (
                    <div className={cn(
                        // Solid backgrounds, no backdrop-filter: a blurred bubble had to be fully
                        // repainted on every height change while a reply streamed in.
                        "px-3.5 py-2.5 text-sm leading-snug transition-colors duration-300",
                        message.role === 'user'
                            ? "bg-primary text-on-primary rounded-[20px_20px_4px_20px] border border-transparent shadow-md" // Organic shape USER
                            : "bg-surface border border-line text-ink rounded-[20px_20px_20px_4px] shadow-sm shadow-shade/5" // Organic shape AI
                    )}>
                        <div className={cn(
                            "prose prose-sm leading-snug prose-p:my-1 prose-p:leading-snug prose-ul:my-1 prose-ol:my-1 prose-li:my-0 prose-li:leading-snug prose-headings:my-1.5 prose-headings:leading-snug [&>*:first-child]:mt-0 [&>*:last-child]:mb-0 prose-pre:bg-surface-muted prose-pre:p-2 prose-pre:rounded-lg prose-pre:overflow-x-auto max-w-none break-words [word-break:break-word] overflow-hidden w-full",
                            message.role === 'user' && "prose-invert text-on-primary prose-p:text-on-primary prose-headings:text-on-primary prose-strong:text-on-primary prose-a:text-on-primary"
                        )}>
                            {/* The login card carries its own text: the reply is not repeated above it. */}
                            {formattedText && !showLoginCard && (
                                <MemoizedMarkdown components={markdownComponents} remarkPlugins={remarkPlugins} urlTransform={urlTransform}>
                                    {/* Strip leading "..." if present (artifact of Zero-Latency Hack) */}
                                    {formattedText.startsWith('...') ? formattedText.substring(3) : formattedText}
                                </MemoizedMarkdown>
                            )}

                            {/* Interactive quick-start chips on the welcome message */}
                            {message.id === 'welcome-msg' && onQuickPrompt && (
                                <div className="mt-2.5 flex flex-col gap-1.5 not-prose" role="group" aria-label="Azioni rapide">
                                    {WELCOME_QUICK_ACTIONS.map(({ icon: Icon, title, subtitle, prompt }) => (
                                        <button
                                            key={title}
                                            type="button"
                                            onClick={() => onQuickPrompt(prompt)}
                                            className="group/chip flex items-center gap-2.5 w-full text-left px-2.5 py-2 min-h-[44px] sm:min-h-0 rounded-xl bg-surface-muted/60 hover:bg-primary-subtle border border-line hover:border-primary/40 transition-colors cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                        >
                                            <span className="p-1.5 rounded-lg bg-primary-subtle text-primary-ink group-hover/chip:bg-primary group-hover/chip:text-on-primary transition-colors shrink-0">
                                                <Icon className="w-4 h-4" aria-hidden="true" />
                                            </span>
                                            <span className="flex-1 min-w-0">
                                                <span className="block text-xs font-semibold text-ink leading-tight">
                                                    {title}
                                                </span>
                                                {subtitle && (
                                                    <span className="block text-[11px] text-ink-muted leading-tight mt-0.5 truncate">
                                                        {subtitle}
                                                    </span>
                                                )}
                                            </span>
                                            <ArrowRight className="w-3.5 h-3.5 text-ink-subtle group-hover/chip:text-primary-ink group-hover/chip:translate-x-0.5 transition-[color,transform] shrink-0" aria-hidden="true" />
                                        </button>
                                    ))}
                                </div>
                            )}

                            {/* Tool Invocations */}
                            {toolInvocations.map((tool, toolIdx) => {
                                if (tool.toolName === LOGIN_TOOL) {
                                    return toolIdx === loginCardIndex ? (
                                        <div key={toolIdx} className="mt-4">
                                            <LoginRequest />
                                        </div>
                                    ) : null;
                                }

                                return (
                                    <ToolStatus
                                        key={toolIdx}
                                        tool={tool}
                                        onImageClick={onImageClick}
                                    />
                                );
                            })}
                        </div>
                    </div>
                )}

                {/* The summary of the request, under the reply that prepared the quote */}
                {showCard && (
                    <ConfirmationCard
                        projectId={sessionId}
                        onAllConfirmed={onCardSignal && (() => onCardSignal(CARD_CONFIRMED_EVENT))}
                        onQuoteSent={onCardSignal && (() => onCardSignal(QUOTE_SENT_EVENT))}
                        onProposalSent={onCardSignal && (() => onCardSignal(PROPOSAL_SENT_EVENT))}
                        onOpenRoom={openRoomSheet}
                    />
                )}

                {/* Quick ways to reach SYD, under a reply that writes a company contact */}
                {showContactActions && identity && <ContactActions identity={identity} />}

                {/* Feedback: thumbs up/down on assistant messages (self-correction loop) */}
                {message.role === 'assistant' && text && sessionId && (
                    <MessageFeedback messageId={message.id} sessionId={sessionId} initialRating={resolvedRating} />
                )}
            </div>
        </motion.div>
    );
});

MessageItem.displayName = 'MessageItem';
