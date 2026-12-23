'use client';

import { useState, useRef, useEffect, useCallback } from "react";
import { useAuth } from "@/hooks/useAuth";
import { useUserPreferences } from "@/hooks/useUserPreferences";
import { User, Lock, Bell, Camera, Save, AlertTriangle, CheckCircle2 } from "lucide-react";
import NextImage from "next/image";
import { updateProfileDisplayName, uploadProfileAvatar } from "@/lib/auth/profile-client";
import { compressImage } from "@/lib/media-utils";
import { AccountSecurityCard } from "@/components/profile/AccountSecurityCard";
import { PasskeyManager } from "@/components/profile/PasskeyManager";
import { SydLoader } from "@/components/ui/SydLoader";
import { usePasskey } from "@/hooks/usePasskey";
import { cn } from "@/lib/utils";

const MAX_AVATAR_BYTES = 5 * 1024 * 1024;

/**
 * Guards the local avatar preview: only a browser-minted object URL may reach
 * the <img src> below.
 *
 * `avatarPreview` is currently assigned only from `URL.createObjectURL`, which
 * can never yield anything but `blob:<origin>/<uuid>` — so today this is
 * belt-and-braces. It is kept because the sibling render branch shows
 * `user.photoURL`, a server-provided string: a future refactor that funnels
 * that (or any other remote value) through the same state would silently turn
 * this into a real `javascript:`-URL sink. It also pins the invariant for
 * CodeQL's js/xss-through-dom, which flags the raw sink (alert #20).
 */
function isObjectUrl(url: string): boolean {
    return url.startsWith('blob:');
}

function ProfileFeedbackBanner({
    errorMessage,
    successMessage,
    compact = false,
}: {
    errorMessage: string | null;
    successMessage: string | null;
    compact?: boolean;
}) {
    if (!errorMessage && !successMessage) return null;

    return (
        <div
            role={errorMessage ? "alert" : "status"}
            className={cn(
                "flex items-center gap-3 rounded-2xl border text-sm font-medium",
                compact ? "px-4 py-3" : "p-4",
                errorMessage
                    ? "bg-danger-subtle border-danger/20 text-danger-ink"
                    : "bg-success-subtle border-success/20 text-success-ink"
            )}
        >
            {errorMessage ? (
                <AlertTriangle className="w-5 h-5 shrink-0" aria-hidden="true" />
            ) : (
                <CheckCircle2 className="w-5 h-5 shrink-0" aria-hidden="true" />
            )}
            <p>{errorMessage || successMessage}</p>
        </div>
    );
}

export default function ProfilePage() {
    const { user, refreshUser } = useAuth();
    const { preferences, updatePreferences, error: preferencesError } = useUserPreferences();
    const { checkHasPasskeys, hasPasskeys } = usePasskey();
    const [isSavingProfile, setIsSavingProfile] = useState(false);
    const [isUploadingAvatar, setIsUploadingAvatar] = useState(false);
    const [displayName, setDisplayName] = useState('');
    const [nameError, setNameError] = useState<string | null>(null);
    const [successMessage, setSuccessMessage] = useState<string | null>(null);
    const [errorMessage, setErrorMessage] = useState<string | null>(null);
    const [feedbackPlacement, setFeedbackPlacement] = useState<'top' | 'save'>('top');
    const [avatarPreview, setAvatarPreview] = useState<string | null>(null);
    const fileInputRef = useRef<HTMLInputElement>(null);
    const nameInputRef = useRef<HTMLInputElement>(null);
    const timersRef = useRef<ReturnType<typeof setTimeout>[]>([]);
    const avatarPreviewRef = useRef<string | null>(null);

    useEffect(() => {
        if (user) {
            checkHasPasskeys();
        }
    }, [user, checkHasPasskeys]);

    const userUid = user?.uid;
    const userDisplayName = user?.displayName;
    useEffect(() => {
        if (userUid) {
            // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: seed the editable field when the user or server displayName changes, not on passkey checks
            setDisplayName(userDisplayName ?? '');
        }
    }, [userUid, userDisplayName]);

    // Clear any pending success-message timers on unmount.
    useEffect(() => {
        const timers = timersRef.current;
        return () => {
            timers.forEach(clearTimeout);
        };
    }, []);

    // Revoke the last blob: preview URL on unmount to avoid leaking it.
    useEffect(() => {
        avatarPreviewRef.current = avatarPreview;
    }, [avatarPreview]);
    useEffect(() => {
        return () => {
            if (avatarPreviewRef.current) {
                URL.revokeObjectURL(avatarPreviewRef.current);
            }
        };
    }, []);

    // Surface a notifications-save failure through the same banner as everything else.
    useEffect(() => {
        if (preferencesError) {
            // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: surface a hook-internal failure in the page's shared banner
            setFeedbackPlacement('top');
            setErrorMessage(preferencesError);
        }
    }, [preferencesError]);

    const initials = user?.displayName
        ? user.displayName.split(' ').map(n => n[0]).join('').toUpperCase()
        : user?.email?.charAt(0).toUpperCase() || 'U';

    const showSuccess = useCallback((message: string, placement: 'top' | 'save' = 'top') => {
        setFeedbackPlacement(placement);
        setErrorMessage(null);
        setSuccessMessage(message);
        const timer = setTimeout(() => setSuccessMessage(null), 3000);
        timersRef.current.push(timer);
    }, []);

    const handleAvatarChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
        const file = e.target.files?.[0];
        if (!file) return;

        setFeedbackPlacement('top');
        setSuccessMessage(null);
        setErrorMessage(null);
        setIsUploadingAvatar(true);

        try {
            const compressed = await compressImage(file);

            if (compressed.size > MAX_AVATAR_BYTES) {
                setErrorMessage("Il file non può superare i 5MB, anche dopo la compressione.");
                return;
            }

            if (avatarPreviewRef.current) {
                URL.revokeObjectURL(avatarPreviewRef.current);
            }
            setAvatarPreview(URL.createObjectURL(compressed));

            const result = await uploadProfileAvatar(compressed);

            if (result.success) {
                await refreshUser();
                // The client SDK user now carries the persisted photoURL, so
                // drop the local blob preview and let it take over.
                if (avatarPreviewRef.current) {
                    URL.revokeObjectURL(avatarPreviewRef.current);
                }
                setAvatarPreview(null);
                showSuccess(result.message || "Foto profilo aggiornata!", 'top');
            } else {
                setErrorMessage(result.message || "Errore durante il caricamento della foto.");
            }
        } catch (error) {
            console.error('[ProfilePage] Avatar upload failed:', error);
            setErrorMessage("Errore di connessione. Riprova.");
        } finally {
            setIsUploadingAvatar(false);
            // Reset so re-selecting the same file re-fires onChange.
            e.target.value = '';
        }
    };

    const handleSaveProfile = async () => {
        setIsSavingProfile(true);
        setFeedbackPlacement('save');
        setSuccessMessage(null);
        setErrorMessage(null);
        setNameError(null);

        try {
            const result = await updateProfileDisplayName(displayName);

            if (result.success) {
                await refreshUser();
                showSuccess(result.message || "Profilo salvato correttamente.", 'save');
            } else {
                const nextNameError = result.errors?.displayName?.[0] ?? null;
                setNameError(nextNameError);
                setErrorMessage(result.message || "Errore durante il salvataggio.");
                if (nextNameError) {
                    nameInputRef.current?.focus();
                }
            }
        } catch (error) {
            console.error('[ProfilePage] Save profile failed:', error);
            setErrorMessage("Errore durante il salvataggio.");
        } finally {
            setIsSavingProfile(false);
        }
    };

    const toggleQuoteNotifications = async () => {
        if (!preferences) return;

        await updatePreferences({
            notifications: {
                ...preferences.notifications,
                quoteReady: !preferences.notifications?.quoteReady
            }
        });
        // Failure (if any) surfaces via the `preferencesError` effect above —
        // useUserPreferences.updatePreferences() never rejects, it records
        // the failure on its own `error` state instead.
    };

    return (
        <div className="max-w-4xl mx-auto space-y-10 pb-20 animate-in fade-in slide-in-from-bottom-4 duration-700">
            {/* Header */}
            <div className="flex flex-col gap-2">
                <h1 className="text-3xl md:text-4xl font-bold text-ink font-serif">Il Tuo <span className="text-accent-ink italic">Profilo</span></h1>
                <p className="text-ink-muted">Gestisci le tue informazioni personali e le preferenze dell&apos;account.</p>
            </div>

            {/* Feedback banner */}
            {feedbackPlacement === 'top' && (
                <ProfileFeedbackBanner errorMessage={errorMessage} successMessage={successMessage} />
            )}

            {/* Profile Section */}
            <div className="flex flex-col md:flex-row items-center gap-8 p-8 glass border border-line rounded-3xl relative overflow-hidden">
                <div className="absolute -top-24 -right-24 w-64 h-64 bg-accent-subtle rounded-full blur-3xl pointer-events-none" />

                <div className="relative">
                    {avatarPreview && isObjectUrl(avatarPreview) ? (
                        // eslint-disable-next-line @next/next/no-img-element -- blob: preview URLs cannot be validated by next/image's remotePatterns check
                        <img
                            src={avatarPreview}
                            alt="Avatar"
                            width={100}
                            height={100}
                            className="w-24 h-24 object-cover rounded-full border-4 border-line shadow-xl"
                        />
                    ) : user?.photoURL ? (
                        <NextImage
                            src={user.photoURL}
                            alt="Avatar"
                            width={100}
                            height={100}
                            // Avatar: no optimizer (old Google photo URLs match no remotePattern).
                            unoptimized
                            className="rounded-full border-4 border-line shadow-xl"
                        />
                    ) : (
                        <div className="w-24 h-24 rounded-full border-4 border-line bg-accent-subtle flex items-center justify-center text-accent-ink font-black text-2xl shadow-xl">
                            {initials}
                        </div>
                    )}
                    <button
                        type="button"
                        aria-label="Cambia la tua foto profilo"
                        onClick={() => fileInputRef.current?.click()}
                        disabled={isUploadingAvatar}
                        className="absolute bottom-0 right-0 p-2 bg-accent text-on-accent border border-transparent rounded-full shadow-lg hover:bg-accent/90 transition-colors disabled:opacity-50"
                    >
                        {isUploadingAvatar ? (
                            <SydLoader size="sm" />
                        ) : (
                            <Camera className="w-4 h-4" />
                        )}
                    </button>
                    <input
                        ref={fileInputRef}
                        type="file"
                        accept="image/jpeg,image/png,image/webp,image/heic"
                        onChange={handleAvatarChange}
                        className="hidden"
                    />
                </div>
                <div className="space-y-2">
                    <p className="text-ink font-medium">Cambia la tua foto profilo</p>
                    <p className="text-ink-muted text-sm">JPG, PNG, WEBP o HEIC. Max 5MB.</p>
                </div>
            </div>

            {/* Info Grid */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                <div className="p-6 glass border border-line rounded-2xl space-y-4">
                    <div className="flex items-center gap-3 text-accent-ink">
                        <User className="w-5 h-5" />
                        <h3 className="font-bold uppercase tracking-widest text-xs">Informazioni Personali</h3>
                    </div>
                    <div className="space-y-4">
                        <div className="space-y-1">
                            <label htmlFor="displayName" className="text-[10px] uppercase font-bold text-ink-muted">Nome Visualizzato</label>
                            <input
                                ref={nameInputRef}
                                id="displayName"
                                type="text"
                                value={displayName}
                                onChange={(e) => {
                                    setDisplayName(e.target.value);
                                    if (nameError) setNameError(null);
                                }}
                                aria-invalid={Boolean(nameError)}
                                aria-describedby={nameError ? "displayName-error" : undefined}
                                placeholder="Il tuo nome"
                                className="w-full bg-transparent border-b border-line focus:border-accent outline-hidden text-ink font-medium py-1 transition-colors"
                            />
                            {nameError && <p id="displayName-error" className="text-xs text-danger-ink">{nameError}</p>}
                        </div>
                        <div className="space-y-1">
                            <label className="text-[10px] uppercase font-bold text-ink-muted">Email</label>
                            <p className="text-ink font-medium">{user?.email}</p>
                        </div>
                    </div>
                </div>

                <div className="p-6 glass border border-line rounded-2xl space-y-4">
                    <div className="flex items-center justify-between">
                        <div className="flex items-center gap-3 text-accent-ink">
                            <Lock className="w-5 h-5" />
                            <h3 className="font-bold uppercase tracking-widest text-xs">Sicurezza Biometrica</h3>
                        </div>
                        {hasPasskeys && (
                            <span className="flex items-center gap-1.5 px-3 py-1 rounded-full bg-success-subtle border border-success/20 text-success-ink text-xs font-bold tracking-wide">
                                <CheckCircle2 className="w-3.5 h-3.5" />
                                ATTIVA
                            </span>
                        )}
                    </div>
                    <div className="space-y-4">
                        <p className="text-sm text-ink-muted leading-relaxed">
                            {hasPasskeys
                                ? "Hai configurato l'accesso biometrico per questo account. Puoi usare FaceID o TouchID per accedere rapidamente."
                                : "Accedi istantaneamente senza password usando FaceID o TouchID sul tuo dispositivo."
                            }
                        </p>

                        <div className="pt-2">
                            <PasskeyManager onChange={checkHasPasskeys} />
                        </div>
                    </div>
                </div>
            </div>

            {/* Password & Sessions */}
            <AccountSecurityCard />

            {/* Notifications */}
            <div className="p-8 glass border border-line rounded-3xl space-y-6">
                <div className="flex items-center gap-3 text-accent-ink">
                    <Bell className="w-5 h-5" />
                    <h3 className="font-bold uppercase tracking-widest text-xs">Preferenze Notifiche</h3>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <div className="flex items-center justify-between p-4 rounded-xl bg-surface hover:bg-surface-muted transition-colors group">
                        <div className="space-y-0.5">
                            <label
                                id="quote-ready-label"
                                htmlFor="quote-ready-switch"
                                className="text-ink font-medium group-hover:text-accent-ink transition-colors cursor-pointer"
                            >
                                Aggiornamenti Preventivi
                            </label>
                            <p id="quote-ready-desc" className="text-sm text-ink-muted">
                                Ricevi notifiche quando i preventivi sono pronti
                            </p>
                        </div>
                        <button
                            id="quote-ready-switch"
                            type="button"
                            role="switch"
                            aria-checked={Boolean(preferences?.notifications?.quoteReady)}
                            aria-labelledby="quote-ready-label"
                            aria-describedby="quote-ready-desc"
                            onClick={toggleQuoteNotifications}
                            className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full border border-transparent transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas ${
                                preferences?.notifications?.quoteReady ? 'bg-primary' : 'bg-line-strong'
                            }`}
                        >
                            <span
                                aria-hidden="true"
                                className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-surface border border-transparent transition-transform ${
                                    preferences?.notifications?.quoteReady ? 'translate-x-6' : 'translate-x-1'
                                }`}
                            />
                        </button>
                    </div>
                </div>
            </div>

            {/* Save Button */}
            <div data-testid="profile-save-section" className="flex flex-col sm:flex-row sm:items-center sm:justify-end gap-4">
                {feedbackPlacement === 'save' && (
                    <ProfileFeedbackBanner
                        errorMessage={errorMessage}
                        successMessage={successMessage}
                        compact
                    />
                )}
                <button
                    type="button"
                    onClick={handleSaveProfile}
                    disabled={isSavingProfile}
                    className="px-8 py-4 bg-accent text-on-accent border border-transparent font-bold rounded-xl hover:bg-accent/90 transition-all shadow-lg flex items-center justify-center gap-3 disabled:opacity-50 disabled:cursor-not-allowed shrink-0"
                >
                    {isSavingProfile ? (
                        <SydLoader size="sm" />
                    ) : (
                        <Save className="w-5 h-5" />
                    )}
                    Salva Modifiche
                </button>
            </div>
        </div>
    );
}
