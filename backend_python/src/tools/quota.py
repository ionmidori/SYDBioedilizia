"""
Quota management system for rate-limiting expensive operations.

This module provides Firestore-based quota tracking to prevent API abuse
by limiting the number of renders and quotes per user per 24-hour window.
Mirrors the logic from ai_core/src/tool-quota.ts.

S2 FIX: Migrated from synchronous `firestore.client()` to async `get_async_firestore_client()`
        to prevent blocking the FastAPI main event loop.
S3 FIX: Quota is now tracked per-project (not per-user) to match business rules.
"""

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal
from zoneinfo import ZoneInfo

from google.cloud.firestore_v1 import async_transactional
from src.core.config import settings
from src.core.exceptions import PermissionDenied, ServiceError
from src.core.exceptions import QuotaExceeded as _AppQuotaExceeded
from src.db.firebase_client import get_async_firestore_client
from src.utils.datetime_utils import utc_now

logger = logging.getLogger(__name__)

# Quota limits - Tiered based on authentication
# Guests (Firebase anonymous accounts): renders and quotes are blocked (AUTH_GATE);
# uploads get a small allowance so a guest can show the room before signing in.
# Every metered tool must appear in both tables: a missing key means unlimited
# (SYD-SEC-02, 19 Dec 2026: uploads were unlimited).
# Model spend (SYD-SEC-03, thresholds set by the owner on 19 Dec 2026):
# `save_quote` counts the quote analyses (the quote model, one call per room),
# `chat_turn` the chat turns of /chat/stream, `card_signal` the hidden turns the
# quote card sends by itself (fixed text; their own allowance, so a client at
# the chat limit still gets the confirmation of the button just pressed; not
# shown to customers).
QUOTA_LIMITS_ANONYMOUS = {
    "generate_render": 0,
    "upload_video": 1,
    "upload_image": 5,
    "upload_document": 2,
    "save_quote": 0,
    "chat_turn": 40,
    "card_signal": 10,
    "transcribe_audio": 100,
}

QUOTA_LIMITS_AUTHENTICATED = {
    "generate_render": 2,
    "save_quote": 15,
    "upload_video": 1,
    "upload_image": 15,
    "upload_document": 5,
    "chat_turn": 300,
    "card_signal": 50,
    "transcribe_audio": 100,
}

# SYD-SEC-06: what all guests behind one network share per day, ten times one
# guest's allowance (owner, 19 Dec 2026): mobile carriers (CGNAT) and iCloud
# Private Relay put unrelated people behind one IPv4, and the audience is
# mostly on iPhone. A new anonymous uid gets a fresh per-uid allowance, never a
# fresh network one. Keyed by `guest_network_key` (src/core/client_ip.py); not
# shown to customers.
QUOTA_LIMITS_GUEST_NETWORK = {
    "chat_turn": 400,
    "card_signal": 100,
    "upload_image": 50,
    "upload_document": 20,
    "upload_video": 10,
    "transcribe_audio": 1000,
}

# Weekly limits (7 days rolling window)
QUOTA_LIMITS_WEEKLY = {
    "generate_render": 7
}

QUOTA_WINDOW_HOURS = 24
QUOTA_WINDOW_WEEKLY_HOURS = 24 * 7
# Sentinel for an unlimited daily quota — a large int (not float('inf')) so the
# remaining count stays int and JSON-serializable.
_UNLIMITED_QUOTA = 10 ** 9


# Firebase UIDs: 20-128 chars, alphanumeric plus dash/underscore
_FIREBASE_UID_RE = re.compile(r'^[a-zA-Z0-9_\-]{20,128}$')
_ANONYMOUS_PREFIXES = ("guest_", "session_", "anon_", "debug-")

def _is_authenticated_user(user_id: str) -> bool:
    """
    Check if user is authenticated based on user_id format.

    L4 FIX: Uses proper Firebase UID regex instead of fragile
    heuristics (isalnum, len>10). Firebase UIDs can contain
    dashes and underscores.
    """
    if not user_id or user_id == "default":
        return False
    if any(user_id.startswith(prefix) for prefix in _ANONYMOUS_PREFIXES):
        return False
    return bool(_FIREBASE_UID_RE.match(user_id))


QuotaPeriod = Literal["daily", "weekly"]


class QuotaReason(StrEnum):
    OK = "ok"
    LIMIT_REACHED = "limit_reached"  # the user used up the allowance
    NOT_AVAILABLE = "not_available"  # the account's tier does not include this feature (limit 0)
    UNAVAILABLE = "unavailable"      # the quota store could not answer (fail-closed)
    NETWORK_LIMIT = "network_limit"  # the guests of this network used up their shared allowance


@dataclass(frozen=True)
class QuotaDecision:
    """Outcome of a quota check.

    `reset_at` is when the allowance renews (LIMIT_REACHED) or when it is worth
    trying again (UNAVAILABLE). `period` says which window was exhausted.
    """

    allowed: bool
    remaining: int
    reset_at: datetime
    reason: QuotaReason = QuotaReason.OK
    period: QuotaPeriod | None = None


_ROME = ZoneInfo("Europe/Rome")

# What each metered tool is called in user-facing text.
_TOOL_LABELS = {
    "upload_video": "caricamenti video",
    "upload_image": "caricamenti foto",
    "upload_document": "caricamenti documenti",
    "generate_render": "render",
    "save_quote": "preparazioni del preventivo",
    "chat_turn": "messaggi in chat",
    "card_signal": "conferme dalla scheda del preventivo",
    "transcribe_audio": "dettature vocali",
}
_PERIOD_LABELS = {"daily": "giornaliero", "weekly": "settimanale"}


def format_reset_it(reset_at: datetime, *, now: datetime | None = None) -> str:
    """When a quota renews, in Italian and in Rome time:
    "oggi dopo le 14:30", "domani dopo le 09:10", "il 23/10 dopo le 09:10".

    The day is judged in Rome, not in UTC, so late-evening resets say "domani".
    A naive datetime is read as UTC.
    """
    if reset_at.tzinfo is None:
        reset_at = reset_at.replace(tzinfo=UTC)
    local = reset_at.astimezone(_ROME)
    today = (now or utc_now()).astimezone(_ROME).date()
    days = (local.date() - today).days
    clock = f"dopo le {local:%H:%M}"
    if days <= 0:
        return f"oggi {clock}"
    if days == 1:
        return f"domani {clock}"
    return f"il {local:%d/%m} {clock}"


class QuotaExceededError(_AppQuotaExceeded):
    """Raised when a user exceeds their quota for a specific tool.

    Extends AppException (status 429) so the global exception handler
    returns a proper APIErrorResponse (with Retry-After) instead of a raw 500.
    """

    def __init__(
        self,
        tool_name: str,
        reset_at: datetime,
        period: QuotaPeriod = "daily",
        *,
        now: datetime | None = None,
    ):
        self.tool_name = tool_name
        self.reset_at = reset_at
        self.period = period
        label = _TOOL_LABELS.get(tool_name, tool_name)
        super().__init__(
            message=(
                f"Hai raggiunto il limite {_PERIOD_LABELS[period]} di {label}. "
                f"Riprova {format_reset_it(reset_at, now=now)}."
            ),
            detail={
                "tool_name": tool_name,
                "reset_at": reset_at.isoformat(),
                "period": period,
            },
        )


class GuestNetworkQuotaExceeded(QuotaExceededError):
    """The guests of one network used up their shared daily allowance
    (SYD-SEC-06). Still a 429 with the renewal time; the text points to a free
    account, whose allowance is per person. It never says what the network
    limit is."""

    def __init__(self, tool_name: str, reset_at: datetime, *, now: datetime | None = None):
        super().__init__(tool_name, reset_at, "daily", now=now)
        label = _TOOL_LABELS.get(tool_name, tool_name)
        self.message = (
            f"Da questa rete gli ospiti hanno raggiunto il limite giornaliero di {label}. "
            f"Accedi con un account gratuito per continuare, oppure riprova {format_reset_it(reset_at, now=now)}."
        )
        self.args = (self.message,)  # str(exc) in logs says the same


class QuotaNotAvailableError(PermissionDenied):
    """The feature is not part of this account's tier (limit 0): a 403, with no
    reset time — waiting does not help."""

    error_code = "FEATURE_NOT_AVAILABLE"

    def __init__(self, tool_name: str):
        self.tool_name = tool_name
        super().__init__(
            message="Questa funzione non è disponibile per il tuo account.",
            detail={"tool_name": tool_name},
        )


class QuotaUnavailableError(ServiceError):
    """The quota store could not answer, so the operation is refused (fail-closed).

    A 503 with the retry time — not a 500, and not a fake "limit reached".
    """

    status_code = 503
    error_code = "QUOTA_UNAVAILABLE"

    def __init__(self, tool_name: str, retry_at: datetime):
        self.tool_name = tool_name
        self.retry_at = retry_at
        super().__init__(
            message="Verifica della quota momentaneamente non disponibile. Riprova tra qualche minuto.",
            detail={"tool_name": tool_name, "reset_at": retry_at.isoformat()},
        )


def _build_quota_doc_id(user_id: str, tool_name: str, project_id: str | None = None) -> str:
    """
    S3 FIX: Build quota document ID. Uses project_id when available
    for per-project quota tracking (matching business rules).
    Falls back to user_id for backward compatibility.
    """
    scope_id = project_id if project_id else user_id
    return f"{scope_id}_{tool_name}"


def _daily_limit(
    data: dict, user_id: str, tool_name: str, *, is_anonymous: bool
) -> tuple[int, int | None] | None:
    """The daily limit for this caller and tool, from the quota document's
    admin fields and the tier: `(limit, custom_limit)`, or None when an admin
    turned the quota off for this document (`bypass_quota`)."""
    if data.get("bypass_quota") is True:
        logger.info(f"[Quota] 🛑 BYPASS ACTIVE on {tool_name}")
        return None
    custom_limit = None
    override_limit = data.get("override_limit")
    if override_limit is not None:
        custom_limit = int(override_limit)
        logger.info(f"[Quota] 🔧 CUSTOM LIMIT ACTIVE on {tool_name}: {custom_limit}")
    is_authenticated = not is_anonymous and _is_authenticated_user(user_id)
    limits = QUOTA_LIMITS_AUTHENTICATED if is_authenticated else QUOTA_LIMITS_ANONYMOUS
    # "Unlimited" is a large int sentinel (not float('inf')) so the remaining
    # count stays int end-to-end and JSON-serializable (Infinity is invalid JSON).
    daily = custom_limit if custom_limit is not None else limits.get(tool_name, _UNLIMITED_QUOTA)
    return daily, custom_limit


async def check_quota(
    user_id: str,
    tool_name: str,
    project_id: str | None = None,
    *,
    is_anonymous: bool,
) -> QuotaDecision:
    """
    Check if the user has remaining quota for the specified tool.
    Supports Daily + Weekly limits and Administrator Overrides.

    S2 FIX: Now fully async using get_async_firestore_client().
    S3 FIX: Quota tracked per-project when project_id is provided.

    Args:
        user_id: Firebase UID.
        tool_name: Name of the tool to check quota for.
        project_id: Optional project/session ID for per-project tracking.
        is_anonymous: The caller is a guest (from the verified token,
            `UserSession.is_guest`). A Firebase anonymous uid has the same shape
            as a registered one, so the uid alone cannot pick the tier.

    Returns:
        A QuotaDecision. When the quota store cannot answer, the decision denies
        the operation (fail-closed) with reason UNAVAILABLE — distinct from a
        genuinely exhausted allowance (LIMIT_REACHED).
    """
    now = utc_now()

    # ENVIRONMENT OVERRIDE: Unlimited quota in development
    if settings.ENV == "development":
        logging.info(f"[Quota] Dev mode active: Bypassing quota for {tool_name}")
        return QuotaDecision(True, 9999, now + timedelta(days=365))

    try:
        db = get_async_firestore_client()
        # Never log doc_id: without a project it is "<uid>_<tool>".
        doc_id = _build_quota_doc_id(user_id, tool_name, project_id)
        quota_ref = db.collection("usage_quotas").document(doc_id)
        doc = await quota_ref.get()

        data = (doc.to_dict() or {}) if doc.exists else {}
        tier_limit = _daily_limit(data, user_id, tool_name, is_anonymous=is_anonymous)
        if tier_limit is None:
            return QuotaDecision(True, 9999, now + timedelta(days=365))
        daily_limit, custom_limit = tier_limit
        is_authenticated = not is_anonymous and _is_authenticated_user(user_id)
        weekly_limit = QUOTA_LIMITS_WEEKLY.get(tool_name)

        if daily_limit <= 0:
            # Not part of this tier (or blocked by an admin override): waiting
            # never helps, so this is not a "limit reached".
            return QuotaDecision(False, 0, now + timedelta(hours=QUOTA_WINDOW_HOURS), QuotaReason.NOT_AVAILABLE)

        logger.info(
            f"[Quota] Checking {tool_name} ({'auth' if is_authenticated else 'anon'}). "
            f"Limit: {daily_limit}/day, {weekly_limit}/week"
        )

        # Check weekly limit (if applicable)
        if weekly_limit:
            weekly_doc_id = f"{doc_id}_weekly"
            weekly_ref = db.collection("usage_quotas").document(weekly_doc_id)
            weekly_doc = await weekly_ref.get()

            if weekly_doc.exists:
                w_data = weekly_doc.to_dict() or {}
                w_count = w_data.get("count", 0)
                w_start = w_data.get("window_start")
                if w_start is not None and hasattr(w_start, 'timestamp'):
                    w_start = datetime.fromtimestamp(w_start.timestamp(), tz=UTC)

                # A malformed doc may lack window_start; skip the weekly check then
                # (mirrors the daily-path `if not window_start` handling below).
                if w_start is not None and now < w_start + timedelta(hours=QUOTA_WINDOW_WEEKLY_HOURS):
                    if w_count >= weekly_limit and custom_limit is None:
                         reset_at = w_start + timedelta(hours=QUOTA_WINDOW_WEEKLY_HOURS)
                         logger.warning(f"[Quota] Weekly limit reached on {tool_name}")
                         return QuotaDecision(False, 0, reset_at, QuotaReason.LIMIT_REACHED, "weekly")

        def _fresh_window() -> QuotaDecision:
            # No usage in the current window: the first use is allowed.
            return QuotaDecision(True, daily_limit - 1, now + timedelta(hours=QUOTA_WINDOW_HOURS))

        # Check daily limit
        if not doc.exists:
            return _fresh_window()

        data = doc.to_dict() or {}
        count = data.get("count", 0)
        window_start = data.get("window_start")

        if not window_start:
            return QuotaDecision(True, daily_limit - 1, now + timedelta(hours=QUOTA_WINDOW_HOURS))

        if hasattr(window_start, 'timestamp'):
            window_start = datetime.fromtimestamp(window_start.timestamp(), tz=UTC)

        if now >= window_start + timedelta(hours=QUOTA_WINDOW_HOURS):
            return _fresh_window()

        # Window active
        reset_at = window_start + timedelta(hours=QUOTA_WINDOW_HOURS)
        remaining = max(0, daily_limit - count)
        allowed = count < daily_limit

        if not allowed:
            logger.warning(
                f"[Quota] Daily limit reached on {tool_name} ({count}/{daily_limit})"
            )
            return QuotaDecision(False, remaining, reset_at, QuotaReason.LIMIT_REACHED, "daily")

        return QuotaDecision(True, remaining, reset_at)

    except Exception as e:
        # SECURITY: fail-closed — deny operations during Firestore outages
        # to prevent quota bypass. Monitor this log for connectivity issues.
        logger.critical(f"[Quota] Firestore error in check_quota (FAIL-CLOSED): {e}", exc_info=True)
        return QuotaDecision(False, 0, now + timedelta(minutes=5), QuotaReason.UNAVAILABLE)


def quota_denial(
    tool_name: str, decision: QuotaDecision
) -> QuotaExceededError | QuotaNotAvailableError | QuotaUnavailableError:
    """The error for a denied decision (its `.message` is the user-facing text,
    shared by HTTP endpoints and agent tools)."""
    if decision.reason is QuotaReason.UNAVAILABLE:
        return QuotaUnavailableError(tool_name, decision.reset_at)
    if decision.reason is QuotaReason.NOT_AVAILABLE:
        return QuotaNotAvailableError(tool_name)
    if decision.reason is QuotaReason.NETWORK_LIMIT:
        return GuestNetworkQuotaExceeded(tool_name, decision.reset_at)
    return QuotaExceededError(tool_name, decision.reset_at, decision.period or "daily")


async def enforce_quota(
    user_id: str,
    tool_name: str,
    project_id: str | None = None,
    *,
    is_anonymous: bool,
) -> QuotaDecision:
    """check_quota, raising for a denial so an endpoint can let it reach the
    global handler: QuotaExceededError (429) when the allowance is used up,
    QuotaNotAvailableError (403) when the tier does not include the tool,
    QuotaUnavailableError (503) when the quota store could not answer.

    `is_anonymous` is required: an endpoint has the verified token, so it
    always says which tier the caller is in.
    """
    decision = await check_quota(user_id, tool_name, project_id, is_anonymous=is_anonymous)
    if not decision.allowed:
        raise quota_denial(tool_name, decision)
    return decision


def _as_utc(value: object) -> datetime | None:
    if value is not None and hasattr(value, "timestamp"):
        return datetime.fromtimestamp(value.timestamp(), tz=UTC)  # type: ignore[attr-defined]
    return None


@dataclass(frozen=True)
class QuotaReservation:
    """A use counted by `reserve_quota`. `window_start` is the daily window the
    use was counted in, `weekly_window_start` the weekly one (tools with a weekly
    limit); None when nothing was counted there (dev mode, admin bypass, no
    weekly limit). `release_quota` gives the use back only to those windows."""

    decision: QuotaDecision
    window_start: datetime | None
    weekly_window_start: datetime | None = None
    # The guest network's document and window (SYD-SEC-06), when counted there.
    network_doc_id: str | None = None
    network_window_start: datetime | None = None


# Several uploads of one caller arrive together (the client sends every selected
# file at once) and their transactions contend for one document. An aborted
# attempt keeps its place in line (google-cloud-firestore retries with the same
# transaction id), so each one waits behind the others: more attempts than the
# 20/minute upload rate limit lets in, so a full burst never ends in a false
# "quota unavailable".
_RESERVE_MAX_ATTEMPTS = 25


def _open_window(data: dict, now: datetime, window_hours: int) -> tuple[datetime | None, int]:
    """The window in progress in a quota document and the uses counted in it:
    `(None, 0)` when there is none (no document, window over, malformed)."""
    start = _as_utc(data.get("window_start"))
    if start is not None and now < start + timedelta(hours=window_hours):
        return start, int(data.get("count", 0))
    return None, 0


def _count_use(
    transaction,
    doc_ref,
    exists: bool,
    window: tuple[datetime | None, int],
    *,
    now: datetime,
    user_id: str,
    tool_name: str,
) -> datetime:
    """Count one use in `window` (from `_open_window`), or open a new window
    with it; returns the window the use was counted in."""
    start, count = window
    if start is not None:
        transaction.update(doc_ref, {"count": count + 1, "last_used": now})
        return start
    fresh = {
        "count": 1,
        "window_start": now,
        "last_used": now,
        "project_id": None,
        "expireAt": now + timedelta(days=30),
    }
    if exists:
        transaction.update(doc_ref, fresh)
    else:
        transaction.set(doc_ref, {**fresh, "user_id": user_id, "tool_name": tool_name})
    return now


async def reserve_quota(
    user_id: str, tool_name: str, *, is_anonymous: bool, network: str | None = None
) -> QuotaReservation:
    """Check the limits and count the use in one Firestore transaction, so
    requests sent together cannot all pass on the same count: a check now and
    an increment after the work let a burst of N requests through with a limit
    below N (uploads SYD-SEC-02, renders SYD-SEC-07). A tool with a weekly limit
    (render) has its weekly document read and written in the same transaction;
    the weekly limit is not checked under an admin override (`override_limit`),
    as in check_quota, but the use is still counted there. Pass the reservation
    to `release_quota` if the work then fails.

    A guest with a `network` key (`guest_network_key`) is also counted, in the
    same transaction, against what every guest of that network shares per day
    (QUOTA_LIMITS_GUEST_NETWORK, SYD-SEC-06): a new anonymous uid does not reset
    it. Registered accounts and tools without a network limit ignore `network`.

    Raises like `enforce_quota`: QuotaExceededError (429; GuestNetworkQuotaExceeded
    for the network allowance), QuotaNotAvailableError (403),
    QuotaUnavailableError (503, fail-closed).
    """
    now = utc_now()
    unlimited = QuotaReservation(QuotaDecision(True, 9999, now + timedelta(days=365)), None)
    if settings.ENV == "development":
        return unlimited

    try:
        db = get_async_firestore_client()
        doc_id = _build_quota_doc_id(user_id, tool_name)
        doc_ref = db.collection("usage_quotas").document(doc_id)
        weekly_limit = QUOTA_LIMITS_WEEKLY.get(tool_name)
        weekly_ref = db.collection("usage_quotas").document(f"{doc_id}_weekly") if weekly_limit else None
        network_limit = QUOTA_LIMITS_GUEST_NETWORK.get(tool_name) if is_anonymous and network else None
        network_doc_id = _build_quota_doc_id(network, tool_name) if network and network_limit else None
        network_ref = db.collection("usage_quotas").document(network_doc_id) if network_doc_id else None

        def _refused(decision: QuotaDecision) -> QuotaReservation:
            return QuotaReservation(decision, None)

        @async_transactional
        async def _reserve(transaction) -> QuotaReservation:
            # Every read before any write: a Firestore transaction requires it.
            snap = await doc_ref.get(transaction=transaction)
            weekly_snap = await weekly_ref.get(transaction=transaction) if weekly_ref is not None else None
            network_snap = await network_ref.get(transaction=transaction) if network_ref is not None else None
            data = (snap.to_dict() or {}) if snap.exists else {}
            tier_limit = _daily_limit(data, user_id, tool_name, is_anonymous=is_anonymous)
            if tier_limit is None:
                return unlimited
            daily_limit, custom_limit = tier_limit
            if daily_limit <= 0:
                return _refused(QuotaDecision(
                    False, 0, now + timedelta(hours=QUOTA_WINDOW_HOURS), QuotaReason.NOT_AVAILABLE
                ))

            weekly: tuple[datetime | None, int] | None = None
            if weekly_snap is not None and weekly_limit:
                weekly_data = (weekly_snap.to_dict() or {}) if weekly_snap.exists else {}
                weekly = _open_window(weekly_data, now, QUOTA_WINDOW_WEEKLY_HOURS)
                weekly_start, weekly_count = weekly
                if custom_limit is None and weekly_start is not None and weekly_count >= weekly_limit:
                    logger.warning(f"[Quota] Weekly limit reached on {tool_name}")
                    return _refused(QuotaDecision(
                        False, 0, weekly_start + timedelta(hours=QUOTA_WINDOW_WEEKLY_HOURS),
                        QuotaReason.LIMIT_REACHED, "weekly",
                    ))

            daily = _open_window(data, now, QUOTA_WINDOW_HOURS)
            daily_start, daily_count = daily
            if daily_start is not None and daily_count >= daily_limit:
                logger.warning(f"[Quota] Daily limit reached on {tool_name} ({daily_count}/{daily_limit})")
                return _refused(QuotaDecision(
                    False, 0, daily_start + timedelta(hours=QUOTA_WINDOW_HOURS), QuotaReason.LIMIT_REACHED, "daily"
                ))

            network_window: tuple[datetime | None, int] | None = None
            if network_snap is not None and network_limit:
                network_data = (network_snap.to_dict() or {}) if network_snap.exists else {}
                network_window = _open_window(network_data, now, QUOTA_WINDOW_HOURS)
                network_start, network_count = network_window
                if network_start is not None and network_count >= network_limit:
                    logger.warning(f"[Quota] Guest network limit reached on {tool_name}")
                    return _refused(QuotaDecision(
                        False, 0, network_start + timedelta(hours=QUOTA_WINDOW_HOURS),
                        QuotaReason.NETWORK_LIMIT, "daily",
                    ))

            counted_in = _count_use(
                transaction, doc_ref, snap.exists, daily, now=now, user_id=user_id, tool_name=tool_name
            )
            remaining = daily_limit - daily_count - 1
            weekly_counted_in = None
            if weekly is not None and weekly_ref is not None and weekly_snap is not None and weekly_limit:
                weekly_counted_in = _count_use(
                    transaction, weekly_ref, weekly_snap.exists, weekly, now=now, user_id=user_id, tool_name=tool_name
                )
                if custom_limit is None:
                    remaining = min(remaining, weekly_limit - weekly[1] - 1)
            network_counted_in = None
            if network_window is not None and network_ref is not None and network_snap is not None:
                # The network key stands in for the uid: the document never links a guest to a network.
                network_counted_in = _count_use(
                    transaction, network_ref, network_snap.exists, network_window,
                    now=now, user_id=network or "", tool_name=tool_name,
                )
            return QuotaReservation(
                QuotaDecision(True, remaining, counted_in + timedelta(hours=QUOTA_WINDOW_HOURS)),
                counted_in,
                weekly_counted_in,
                network_doc_id if network_counted_in else None,
                network_counted_in,
            )

        reservation = await _reserve(db.transaction(max_attempts=_RESERVE_MAX_ATTEMPTS))
    except Exception as e:  # fail-closed, like check_quota
        logger.critical(f"[Quota] Firestore error in reserve_quota (FAIL-CLOSED): {e}", exc_info=True)
        reservation = QuotaReservation(
            QuotaDecision(False, 0, now + timedelta(minutes=5), QuotaReason.UNAVAILABLE), None
        )

    if not reservation.decision.allowed:
        raise quota_denial(tool_name, reservation.decision)
    return reservation


async def release_quota(user_id: str, tool_name: str, reservation: QuotaReservation) -> None:
    """Give back the use `reservation` counted, when the work failed: to each
    counter (daily, weekly, guest network) only if something was counted there and the counter
    is still in that window (a new window must not get an extra use). Best
    effort: an error is logged, never raised (the caller is already failing)."""
    if reservation.window_start is None:
        return
    try:
        db = get_async_firestore_client()
        doc_id = _build_quota_doc_id(user_id, tool_name)
        counted = [(db.collection("usage_quotas").document(doc_id), reservation.window_start)]
        if reservation.weekly_window_start is not None:
            counted.append(
                (db.collection("usage_quotas").document(f"{doc_id}_weekly"), reservation.weekly_window_start)
            )
        if reservation.network_doc_id and reservation.network_window_start is not None:
            counted.append(
                (db.collection("usage_quotas").document(reservation.network_doc_id), reservation.network_window_start)
            )

        @async_transactional
        async def _release(transaction) -> None:
            snaps = [await ref.get(transaction=transaction) for ref, _ in counted]
            for (ref, window_start), snap in zip(counted, snaps, strict=True):
                data = (snap.to_dict() or {}) if snap.exists else {}
                count = int(data.get("count", 0))
                if count > 0 and _as_utc(data.get("window_start")) == window_start:
                    transaction.update(ref, {"count": count - 1})

        await _release(db.transaction(max_attempts=_RESERVE_MAX_ATTEMPTS))
    except Exception as e:  # best effort: the caller's own error is what it reports
        logger.error(f"[Quota] Error releasing {tool_name}: {e}", exc_info=True)


@dataclass(frozen=True)
class QuotaUsage:
    """What is left of a daily allowance, read without counting a use
    (`read_quota_usage`). `limit` and `remaining` are None when the account has
    no limit; `reset_at` is when the window in progress renews, None when no
    window is open (the whole allowance is there)."""

    limit: int | None
    remaining: int | None
    reset_at: datetime | None


async def read_quota_usage(user_id: str, tool_name: str, *, is_anonymous: bool) -> QuotaUsage:
    """The caller's allowance left for a tool, for the agent to tell the
    customer (get_company_info "limiti"). Read only: nothing is counted, and
    the limit checked at the next use is still `reserve_quota`'s or
    `check_quota`'s. Same documents and tier as theirs; a weekly limit (render)
    lowers what is left when it binds first. Errors from the store are raised:
    the caller decides what to say."""
    if settings.ENV == "development":
        return QuotaUsage(None, None, None)
    db = get_async_firestore_client()
    doc_id = _build_quota_doc_id(user_id, tool_name)
    snap = await db.collection("usage_quotas").document(doc_id).get()
    data = (snap.to_dict() or {}) if snap.exists else {}
    tier_limit = _daily_limit(data, user_id, tool_name, is_anonymous=is_anonymous)
    if tier_limit is None:
        return QuotaUsage(None, None, None)
    limit, custom_limit = tier_limit
    if limit <= 0:
        return QuotaUsage(0, 0, None)

    now = utc_now()
    remaining, reset_at = limit, None
    window_start = _as_utc(data.get("window_start"))
    if window_start is not None and now < window_start + timedelta(hours=QUOTA_WINDOW_HOURS):
        remaining = max(0, limit - int(data.get("count", 0)))
        reset_at = window_start + timedelta(hours=QUOTA_WINDOW_HOURS)

    weekly_limit = QUOTA_LIMITS_WEEKLY.get(tool_name)
    if weekly_limit and custom_limit is None:  # check_quota skips the weekly limit under an override
        weekly_snap = await db.collection("usage_quotas").document(f"{doc_id}_weekly").get()
        weekly = (weekly_snap.to_dict() or {}) if weekly_snap.exists else {}
        weekly_start = _as_utc(weekly.get("window_start"))
        if weekly_start is not None and now < weekly_start + timedelta(hours=QUOTA_WINDOW_WEEKLY_HOURS):
            weekly_left = max(0, weekly_limit - int(weekly.get("count", 0)))
            weekly_reset = weekly_start + timedelta(hours=QUOTA_WINDOW_WEEKLY_HOURS)
            if weekly_left < remaining:
                remaining, reset_at = weekly_left, weekly_reset
            elif weekly_left == 0:  # both used up: nothing comes back before the later renewal
                reset_at = max(reset_at or weekly_reset, weekly_reset)
    return QuotaUsage(limit, remaining, reset_at)
