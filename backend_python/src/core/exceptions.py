from typing import Any


class AppException(Exception):
    """Base class for all application exceptions."""
    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"
    message: str = "An unexpected error occurred."

    def __init__(
        self,
        message: str | None = None,
        error_code: str | None = None,
        status_code: int | None = None,
        detail: dict[str, Any] | None = None
    ):
        if message:
            self.message = message
        if error_code:
            self.error_code = error_code
        if status_code:
            self.status_code = status_code

        super().__init__(self.message)
        self.detail = detail or {}

class ResourceNotFound(AppException):
    status_code = 404
    error_code = "RESOURCE_NOT_FOUND"

class AuthError(AppException):
    status_code = 401
    error_code = "AUTH_ERROR"

class PermissionDenied(AppException):
    status_code = 403
    error_code = "PERMISSION_DENIED"

class AppCheckError(AppException):
    status_code = 403
    error_code = "APP_CHECK_FAILED"


class EdgeOriginError(AppException):
    status_code = 403
    error_code = "EDGE_ORIGIN_REQUIRED"
    message = "Access denied."

class RecentLoginRequiredError(AppException):
    """Step-up: the sign-in (`auth_time`) is older than the route allows (admin
    powers without App Check, account erasure). The client signs in again and
    retries. `detail.reason` stays for clients that read the old
    APP_CHECK_FAILED form."""
    status_code = 403
    error_code = "RECENT_LOGIN_REQUIRED"

    def __init__(self) -> None:
        super().__init__(message="Recent sign-in required", detail={"reason": "recent_login_required"})

class ServiceError(AppException):
    """Exceptions related to external services (AI, DB, etc.)"""
    status_code = 502
    error_code = "SERVICE_ERROR"

class AIServiceError(ServiceError):
    error_code = "AI_GENERATION_FAILED"

class QuotaExceeded(AppException):
    status_code = 429
    error_code = "QUOTA_EXCEEDED"


# ─── GDPR erasure (src/services/erasure) ──────────────────────────────────────

class ErasureInProgressError(AppException):
    """Another run is erasing this user right now (double request, scheduler)."""
    status_code = 409
    error_code = "GDPR_ERASURE_IN_PROGRESS"

    def __init__(self) -> None:
        super().__init__(message="La cancellazione dell'account è già in corso.")


class ErasureIncompleteError(AppException):
    """The erasure started (the account is disabled) but a step failed: the
    scheduled job resumes it. Not a final failure, hence 503."""
    status_code = 503
    error_code = "GDPR_ERASURE_PENDING"

    def __init__(self) -> None:
        super().__init__(
            message="La cancellazione dell'account è stata avviata e verrà completata automaticamente."
        )


# ─── Quote / HITL Domain (skill: error-handling-patterns) ─────────────────────

class QuoteNotFoundError(ResourceNotFound):
    """Quote document does not exist in Firestore for the given project."""
    error_code = "QUOTE_NOT_FOUND"

    def __init__(self, project_id: str) -> None:
        super().__init__(
            message=f"Quote not found for project '{project_id}'.",
            detail={"project_id": project_id},
        )


class EmptyQuoteError(AppException):
    """The client tried to submit a quote draft without any item."""
    status_code = 422
    error_code = "QUOTE_EMPTY"

    def __init__(self, project_id: str) -> None:
        super().__init__(
            message="The quote has no items yet: complete it in the chat before sending it.",
            detail={"project_id": project_id},
        )


class RoomNotFoundError(ResourceNotFound):
    """Room does not exist within the given project."""
    error_code = "ROOM_NOT_FOUND"

    def __init__(self, project_id: str, room_id: str) -> None:
        super().__init__(
            message=f"Room '{room_id}' not found in project '{project_id}'.",
            detail={"project_id": project_id, "room_id": room_id},
        )


class PasskeyNotFoundError(ResourceNotFound):
    """The user has no passkey with this id (the same answer when it belongs to someone else)."""
    error_code = "PASSKEY_NOT_FOUND"

    def __init__(self) -> None:
        super().__init__(message="Passkey non trovata.")


class RoomLimitError(AppException):
    """The project already has the maximum number of rooms."""
    status_code = 409
    error_code = "ROOM_LIMIT_REACHED"

    def __init__(self, project_id: str, limit: int) -> None:
        super().__init__(
            message=f"Project '{project_id}' already has {limit} rooms.",
            detail={"project_id": project_id, "limit": limit},
        )


class ProjectFileNotFoundError(ResourceNotFound):
    """File does not exist within the given project."""
    error_code = "FILE_NOT_FOUND"

    def __init__(self, project_id: str, file_id: str) -> None:
        super().__init__(
            message=f"File '{file_id}' not found in project '{project_id}'.",
            detail={"project_id": project_id, "file_id": file_id},
        )


class EndpointDeprecatedError(AppException):
    """Legacy endpoint permanently retired (410 Gone)."""
    status_code = 410
    error_code = "ENDPOINT_DEPRECATED"
    message = "This endpoint has been retired. Use /api/upload/* instead."


class StorageDeleteError(ServiceError):
    """Failed to delete the underlying object from Cloud Storage."""
    status_code = 502
    error_code = "STORAGE_DELETE_FAILED"
    message = "Impossibile eliminare il file dallo storage. Riprova tra poco."


class FileMetadataSaveError(ServiceError):
    """Failed to persist uploaded file metadata in Firestore (blob rolled back)."""
    status_code = 502
    error_code = "FILE_METADATA_SAVE_FAILED"
    message = "Impossibile completare il salvataggio del file. Riprova tra poco."


class UploadSessionNotFoundError(ResourceNotFound):
    """Pending resumable upload session does not exist or belongs to another caller."""
    error_code = "UPLOAD_SESSION_NOT_FOUND"
    message = "Sessione di caricamento non trovata. Riprova a caricare il file."


class UploadSessionExpiredError(AppException):
    """Pending resumable upload session expired before completion."""
    status_code = 410
    error_code = "UPLOAD_SESSION_EXPIRED"
    message = "La sessione di caricamento è scaduta. Riprova a caricare il file."


class QuoteAlreadyApprovedError(AppException):
    """Attempt to approve an already-approved quote (idempotency guard)."""
    status_code = 409
    error_code = "QUOTE_ALREADY_APPROVED"

    def __init__(self, project_id: str) -> None:
        super().__init__(
            message=f"Quote for project '{project_id}' is already approved.",
            detail={"project_id": project_id},
        )


class CheckpointError(ServiceError):
    """Checkpoint operation failed (e.g. quote state save/resume in Firestore)."""
    error_code = "CHECKPOINT_ERROR"

    def __init__(self, thread_id: str, reason: str) -> None:
        super().__init__(
            message=f"Checkpoint operation failed for thread '{thread_id}': {reason}",
            detail={"thread_id": thread_id, "reason": reason},
        )


class PDFGenerationError(ServiceError):
    """WeasyPrint/Jinja2 rendering failed (CPU-bound, run_in_threadpool)."""
    error_code = "PDF_GENERATION_ERROR"

    def __init__(self, project_id: str, reason: str) -> None:
        super().__init__(
            message=f"PDF generation failed for project '{project_id}': {reason}",
            detail={"project_id": project_id, "reason": reason},
        )


class PDFUploadError(ServiceError):
    """Firebase Storage upload of the generated PDF failed."""
    error_code = "PDF_UPLOAD_ERROR"

    def __init__(self, project_id: str, reason: str) -> None:
        super().__init__(
            message=f"PDF upload failed for project '{project_id}': {reason}",
            detail={"project_id": project_id, "reason": reason},
        )


# ─── Quote review workflow (Phase 128 — admin HITL) ───────────────────────────

class AdminRequiredError(PermissionDenied):
    """Caller is authenticated but lacks the `role=admin` custom claim (or MFA)."""
    error_code = "ADMIN_REQUIRED"

    def __init__(self, reason: str = "Admin role required.") -> None:
        super().__init__(message=reason)


class InvalidQuoteTransitionError(AppException):
    """The requested action is not allowed from the quote's current status."""
    status_code = 409
    error_code = "INVALID_TRANSITION"

    def __init__(self, current_status: str, event: str) -> None:
        super().__init__(
            message=f"Action '{event}' is not allowed when the quote is '{current_status}'.",
            detail={"status": current_status, "event": event},
        )


class QuoteVersionConflictError(AppException):
    """Optimistic-concurrency check failed: the quote changed since it was read."""
    status_code = 409
    error_code = "VERSION_CONFLICT"

    def __init__(self, project_id: str, expected_version: int, current_version: int) -> None:
        super().__init__(
            message="The quote was modified by someone else. Reload and retry.",
            detail={
                "project_id": project_id,
                "expected_version": expected_version,
                "current_version": current_version,
            },
        )


class ProposalNotFoundError(ResourceNotFound):
    """The quote has no AI revision proposal (or it is not readable)."""
    error_code = "PROPOSAL_NOT_FOUND"

    def __init__(self, project_id: str) -> None:
        super().__init__(message="No AI revision proposal for this quote.", detail={"project_id": project_id})


class RevisionNotFoundError(ResourceNotFound):
    """The quote has no revision with that version."""
    error_code = "REVISION_NOT_FOUND"

    def __init__(self, version: int) -> None:
        super().__init__(message="Revision not found.", detail={"version": version})


class RevisionNotRestorableError(AppException):
    """Only a revision older than the current version can be restored."""
    status_code = 409
    error_code = "REVISION_NOT_RESTORABLE"

    def __init__(self, project_id: str, version: int, current_version: int) -> None:
        super().__init__(
            message="Only an earlier revision can be restored.",
            detail={"project_id": project_id, "version": version, "current_version": current_version},
        )


class ProposalOutdatedError(AppException):
    """The AI revision proposal was made on an older version, or is already applied."""
    status_code = 409
    error_code = "PROPOSAL_OUTDATED"

    def __init__(self, project_id: str, based_on_version: int, current_version: int, applied: bool) -> None:
        super().__init__(
            message="The AI proposal is outdated: the quote changed after it was made.",
            detail={
                "project_id": project_id,
                "based_on_version": based_on_version,
                "current_version": current_version,
                "applied": applied,
            },
        )


class PriceBookConflictError(AppException):
    """The price book changed since the editor read it (optimistic concurrency)."""
    status_code = 409
    error_code = "VERSION_CONFLICT"

    def __init__(self, expected_version: int, current_version: int) -> None:
        super().__init__(
            message="The price book was modified by someone else. Reload and retry.",
            detail={"expected_version": expected_version, "current_version": current_version},
        )


class PriceBookSkuInUseError(AppException):
    """A save would remove, rename or re-unit SKUs that the AI's assembly library uses."""
    status_code = 422
    error_code = "PRICE_BOOK_SKU_IN_USE"

    def __init__(self, skus: list[str]) -> None:
        super().__init__(
            message=(
                "These SKUs are used by the assembly library (renovation_assemblies.json) and cannot be "
                f"removed, renamed or given another unit: {', '.join(skus[:10])}."
            ),
            detail={"skus": skus},
        )


class CompanyInfoConflictError(AppException):
    """The company info changed since the editor read it (optimistic concurrency)."""
    status_code = 409
    error_code = "VERSION_CONFLICT"

    def __init__(self, expected_version: int, current_version: int) -> None:
        super().__init__(
            message="The company info was modified by someone else. Reload and retry.",
            detail={"expected_version": expected_version, "current_version": current_version},
        )


class QuoteLockedError(AppException):
    """Another admin holds the review lock on this quote."""
    status_code = 409
    error_code = "QUOTE_LOCKED"

    def __init__(self, project_id: str, locked_by: str) -> None:
        super().__init__(
            message="The quote is being reviewed by another admin.",
            detail={"project_id": project_id, "locked_by": locked_by},
        )


class QuoteDeliveryPendingError(AppException):
    """The quote's email is still being delivered: it cannot be revised or sent again yet."""
    status_code = 409
    error_code = "DELIVERY_PENDING"

    def __init__(self, project_id: str) -> None:
        super().__init__(
            message="The quote email is still being delivered; wait for it to go out, then try again.",
            detail={"project_id": project_id},
        )


class PreconditionRequiredError(AppException):
    """A write that needs optimistic concurrency was sent without If-Match."""
    status_code = 428
    error_code = "PRECONDITION_REQUIRED"

    def __init__(self) -> None:
        super().__init__(message='Send the version you read in the If-Match header (e.g. "v3").')


class MediaNotFoundError(ResourceNotFound):
    """The requested media is not attached to this quote."""
    error_code = "MEDIA_NOT_FOUND"

    def __init__(self, media_id: str) -> None:
        super().__init__(message="Media not found for this quote.", detail={"media_id": media_id})


class IdempotencyKeyRequiredError(AppException):
    """A send was requested without an Idempotency-Key header."""
    status_code = 428
    error_code = "IDEMPOTENCY_KEY_REQUIRED"

    def __init__(self) -> None:
        super().__init__(message="Send a unique Idempotency-Key header (8-128 chars) with every send request.")


# ─── Guest → account claim (src/services/guest_claim) ─────────────────────────

class GuestClaimDenied(PermissionDenied):
    """The caller cannot move a guest's chats: no valid proof of being that
    guest, or the account is not one chats may move from/to. The message is
    shown to the user as is."""
    error_code = "GUEST_CLAIM_DENIED"


# ─── The user's chat (src/services/user_chat) ─────────────────────────────────

class UserChatSignInRequired(PermissionDenied):
    """Only a registered user has a chat chosen by the backend."""
    error_code = "USER_CHAT_SIGN_IN_REQUIRED"

    def __init__(self) -> None:
        super().__init__(message="Accedi con il tuo account per aprire la tua chat.")


class SessionUnavailable(AppException):
    """The chat session could not be opened or checked (Firestore error): the
    turn is refused before the stream starts instead of running on a session
    that may lack its owner (audit F-13)."""
    status_code = 503
    error_code = "SESSION_UNAVAILABLE"

    def __init__(self) -> None:
        super().__init__(message="Non riesco ad aprire la chat in questo momento. Riprova tra poco.")


class ChatMerged(AppException):
    """The chat was merged into the user's chat (archived): turns go there."""
    status_code = 409
    error_code = "CHAT_MERGED"

    def __init__(self) -> None:
        super().__init__(message="Questa conversazione è stata unita alla tua chat. Ricarica la pagina per continuare.")


class UserChatMismatch(AppException):
    """A registered user's turn for a chat that is not theirs (`users/{uid}.chat_id`):
    the client asks /api/me/chat again and sends the turn there."""
    status_code = 409
    error_code = "USER_CHAT_MISMATCH"

    def __init__(self) -> None:
        super().__init__(message="La tua chat è cambiata. Ricarica la pagina per continuare.")


class ChatFrozen(AppException):
    """The client opened another chat: this one stays as it was left until they open it
    again (src/db/projects/freeze.py)."""
    status_code = 409
    error_code = "CHAT_FROZEN"

    def __init__(self) -> None:
        super().__init__(message="Questa chat è in pausa: riaprila dall'elenco delle chat per continuare.")


class ChatNotOpenable(AppException):
    """The chat cannot become the user's again: in the bin, merged into another one, or
    its quote was deleted."""
    status_code = 409
    error_code = "CHAT_NOT_OPENABLE"

    def __init__(self) -> None:
        super().__init__(message="Questa chat non si può riaprire.")


# ─── Confirmation card (Phase 140, step 3) ────────────────────────────────────

class ConfirmationSectionNotFoundError(ResourceNotFound):
    """The section is no quote unit of the project, so there is nothing to confirm."""
    error_code = "CONFIRMATION_SECTION_NOT_FOUND"

    def __init__(self, section_key: str) -> None:
        super().__init__(message="Questa sezione non ha nulla da confermare.", detail={"section_key": section_key})


class ConfirmationInvalidError(AppException):
    """An element choice the assembly library does not offer for the section."""
    status_code = 422
    error_code = "CONFIRMATION_INVALID"

    def __init__(self, section_key: str) -> None:
        super().__init__(
            message="Questa scelta non è disponibile per la sezione.", detail={"section_key": section_key}
        )


class ProposalNotPendingError(AppException):
    """The card asked to send a change, but no change waits for the client's confirmation."""
    status_code = 404
    error_code = "PROPOSAL_NOT_PENDING"
    message = "Non c'è nessuna modifica da inviare: descrivimi in chat cosa vuoi cambiare."


class QuoteNoLongerWithAdminError(AppException):
    """The quote left the admin's hands (sent or rejected) before the client sent the change:
    the staged change is dropped, the client asks it again on the new quote."""
    status_code = 409
    error_code = "QUOTE_NO_LONGER_PENDING"
    message = "Il preventivo è cambiato nel frattempo: scrivimi di nuovo in chat la modifica che vuoi."


class QuoteNotEditableError(AppException):
    """The quote is with the team (or was sent): the card cannot change it."""
    status_code = 409
    error_code = "QUOTE_NOT_EDITABLE"
    message = "Il preventivo è già stato inviato: per cambiare qualcosa scrivi in chat."


class WindowsChangedError(AppException):
    """The section's windows are no longer the ones the card showed (the chat or another
    device saved since): replacing them would drop rows the client never saw."""
    status_code = 409
    error_code = "WINDOWS_CHANGED"
    message = "Le finestre sono cambiate nel frattempo: controlla le righe aggiornate e conferma di nuovo."

    def __init__(self, section_key: str) -> None:
        super().__init__(detail={"section_key": section_key})


# Every PDF refusal tells the client what to do and to contact SYD for help
# (owner, 20 Dec 2026). These defaults name no contact detail: callers append
# the current phone and email (src/services/support_contact.py).
_CONTACT_SYD = "Se ti serve aiuto, contatta SYD Bioedilizia."


class DocumentRejectedError(AppException):
    """An uploaded document failed the safety scan (SYD-SEC-08).

    The message names no filter: the reason would tell an attacker what to change.
    """
    status_code = 422
    error_code = "DOCUMENT_REJECTED"
    message = f"Questo documento non può essere usato. Prova con un altro file. {_CONTACT_SYD}"


class DocumentScanUnavailableError(AppException):
    """Model Armor gave no verdict (error or timeout): retry later."""
    status_code = 503
    error_code = "DOCUMENT_SCAN_UNAVAILABLE"
    message = (
        "Il controllo dei documenti non è disponibile in questo momento. Riprova tra qualche minuto. "
        f"{_CONTACT_SYD}"
    )


class DocumentNotScannableError(AppException):
    """The PDF cannot be scanned (a page too heavy, damaged, protected, ...).

    An unscanned document would reach the model unchecked, so it is refused; the
    message (set by the caller for each reason) tells the client what to change.
    """
    status_code = 422
    error_code = "DOCUMENT_NOT_SCANNABLE"
    message = f"Non riusciamo a controllare questo PDF. Prova con un PDF più semplice. {_CONTACT_SYD}"


class DocumentTooLargeError(AppException):
    """A PDF over MAX_DOCUMENT_SIZE."""
    status_code = 413
    error_code = "DOCUMENT_TOO_LARGE"
    message = f"Il PDF supera i 15 MB. Dividilo in più file più piccoli. {_CONTACT_SYD}"


class ImageTooLargeError(AppException):
    """A photo over MAX_IMAGE_PIXELS (src/core/media_policy.py)."""
    status_code = 413
    error_code = "IMAGE_TOO_LARGE"
    message = (
        "La foto è troppo grande: supera i 50 megapixel. Riducila o scattala con una risoluzione "
        f"più bassa e riprova. {_CONTACT_SYD}"
    )


# ─── Voice dictation (Speech-to-Text) ─────────────────────────────────────────

class AudioValidationError(AppException):
    """Uploaded audio failed MIME allowlist or binary magic-bytes inspection."""
    status_code = 400
    error_code = "AUDIO_INVALID_FORMAT"
    message = "Formato audio non supportato. Riprova a registrare il messaggio."


class AudioEmptyError(AppException):
    """Uploaded audio payload is empty or too short to contain speech."""
    status_code = 400
    error_code = "AUDIO_EMPTY"
    message = "Nessun audio rilevato. Parla vicino al microfono e riprova."


class AudioTooLargeError(AppException):
    """Uploaded audio payload exceeds TRANSCRIBE_MAX_BYTES."""
    status_code = 413
    error_code = "AUDIO_TOO_LARGE"
    message = "La registrazione supera il limite massimo consentito (5 MB). Prova con un messaggio più breve."


class TranscriptionServiceError(ServiceError):
    """Vertex AI speech-to-text failed or returned an unusable error."""
    status_code = 502
    error_code = "TRANSCRIPTION_FAILED"
    message = "Trascrizione vocale momentaneamente non disponibile. Riprova tra poco o scrivi il messaggio."


class TranscriptionTimeoutError(ServiceError):
    """Vertex AI speech-to-text exceeded TRANSCRIBE_TIMEOUT_SECONDS."""
    status_code = 504
    error_code = "TRANSCRIPTION_TIMEOUT"
    message = "La trascrizione ha impiegato troppo tempo. Riprova con un messaggio più breve."
