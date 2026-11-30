"""
Dashboard numbers and GDPR health for the admin console (SYD Control).

Queries reuse only the existing Firestore collection-group indexes in
`firestore.indexes.json` (`(doc_type, status, updated_at)` and `(doc_type, updated_at)`),
single-field `erasure_jobs.status` counts, and a 1-doc read on
`app_config/gdpr_lifecycle_last_run`:

* counts per status — `count()` aggregations (0 document reads);
* open quotes — capped at `OPEN_CAP` for pending value, SLA 48h breaches, and top-6 priority queue;
* period quotes — capped at `PERIOD_CAP` for period funnel, series, conversion, median response time,
  room distribution, media activity, and delivery issues;
* legacy 8-week approvals — preserved for backward compatibility (`weekly_approvals`, `recent_approvals`).
"""
from __future__ import annotations

import asyncio
import logging
import statistics
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from google.api_core.exceptions import GoogleAPICallError
from google.cloud.firestore_v1 import Query
from google.cloud.firestore_v1.base_query import FieldFilter
from pydantic import ValidationError

from src.core.money import sum_amounts, to_cents
from src.schemas.admin_content import (
    AdminKpis,
    GdprErasureCounts,
    GdprHealth,
    GdprLastRun,
    KpiRange,
    KpiSeriesPoint,
    MediaActivity,
    PriorityQueueItem,
    QuoteFunnel,
    RecentApproval,
    RetentionSummary,
    RoomDistributionItem,
    TestimonialStats,
    WeeklyApprovals,
)

logger = logging.getLogger(__name__)

STATUSES = ("draft", "pending_review", "in_review", "approved", "sent", "rejected")
OPEN_STATUSES = ["pending_review", "in_review"]
DECIDED_STATUSES = ["approved", "sent"]
DELIVERY_ISSUE_STATUSES = frozenset({"bounced", "complained", "failed"})
WEEKS = 8
OPEN_CAP = 500
APPROVALS_CAP = 500
PERIOD_CAP = 500
RECENT = 6
PRIORITY_QUEUE_CAP = 6
ROOMS_CAP = 6
SLA_HOURS = 48.0
LOCK_LEASE = timedelta(minutes=30)

_GDPR_LAST_RUN_COLLECTION = "app_config"
_GDPR_LAST_RUN_DOC = "gdpr_lifecycle_last_run"
_MONTHS_IT = ("", "Gen", "Feb", "Mar", "Apr", "Mag", "Giu", "Lug", "Ago", "Set", "Ott", "Nov", "Dic")


def _quotes(db: Any) -> Any:
    return db.collection_group("private_data").where(filter=FieldFilter("doc_type", "==", "quote"))


async def _count_status(db: Any, status: str) -> int:
    # order_by keeps the query on the (doc_type, status, updated_at) index.
    query = (
        _quotes(db)
        .where(filter=FieldFilter("status", "==", status))
        .order_by("updated_at", direction=Query.DESCENDING)
    )
    result = await query.count(alias="n").get()
    return int(result[0][0].value)


async def testimonial_stats(db: Any) -> TestimonialStats:
    async def count(status: str) -> int:
        result = await db.collection("testimonials").where(filter=FieldFilter("status", "==", status)).count(
            alias="n"
        ).get()
        return int(result[0][0].value)

    pending, approved, rejected = await asyncio.gather(count("pending"), count("approved"), count("rejected"))
    return TestimonialStats(pending=pending, approved=approved, rejected=rejected)


async def read_gdpr_health(db: Any) -> tuple[GdprErasureCounts, GdprLastRun | None]:
    """Read aggregated `erasure_jobs` counts (zero PII) and last lifecycle run metadata."""

    async def count_erasure(status: str) -> int:
        result = await (
            db.collection("erasure_jobs").where(filter=FieldFilter("status", "==", status)).count(alias="n").get()
        )
        return int(result[0][0].value)

    running, failed, completed, last_snap = await asyncio.gather(
        count_erasure("running"),
        count_erasure("failed"),
        count_erasure("completed"),
        db.collection(_GDPR_LAST_RUN_COLLECTION).document(_GDPR_LAST_RUN_DOC).get(),
    )
    counts = GdprErasureCounts(running=running, failed=failed, completed=completed)
    last_run: GdprLastRun | None = None
    if last_snap.exists:
        raw = last_snap.to_dict() or {}
        try:
            last_run = GdprLastRun.model_validate(raw)
        except ValidationError:
            logger.warning("Ignoring malformed %s/%s document", _GDPR_LAST_RUN_COLLECTION, _GDPR_LAST_RUN_DOC)
    return counts, last_run


async def record_lifecycle_run(
    db: Any,
    now: datetime,
    result: Any,
    sanitized_errors: list[str] | None = None,
) -> None:
    """Persist non-PII summary of the latest GDPR lifecycle pass (best-effort)."""
    try:
        errors = sanitized_errors if sanitized_errors is not None else getattr(result, "errors", [])
        retention_raw = getattr(result, "retention", None)
        retention_dict = RetentionSummary.model_validate(retention_raw).model_dump() if retention_raw else None
        payload: dict[str, Any] = {
            "ran_at": now,
            "status": "ok" if not getattr(result, "errors", []) else "partial_errors",
            "warned": int(getattr(result, "warned", 0)),
            "disabled": int(getattr(result, "disabled", 0)),
            "anonymized": int(getattr(result, "anonymized", 0)),
            "errors_count": len(errors),
            "retention": retention_dict,
        }
        await db.collection(_GDPR_LAST_RUN_COLLECTION).document(_GDPR_LAST_RUN_DOC).set(payload)
    except (GoogleAPICallError, OSError, RuntimeError, ValidationError) as exc:
        logger.warning("Failed to persist GDPR last run metadata (%s)", type(exc).__name__)


def _aware(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _last_sunday(year: int, month: int) -> date:
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def rome_offset(moment: datetime) -> timedelta:
    """UTC offset of Italy at `moment`: CEST (+2h) from the last Sunday of March
    01:00 UTC to the last Sunday of October 01:00 UTC, else CET (+1h).
    (No tz database needed: it is not installed on every platform we run on.)"""
    utc = moment.astimezone(UTC)
    start = datetime.combine(_last_sunday(utc.year, 3), time(1), tzinfo=UTC)
    end = datetime.combine(_last_sunday(utc.year, 10), time(1), tzinfo=UTC)
    return timedelta(hours=2) if start <= utc < end else timedelta(hours=1)


def _local_date(moment: datetime) -> date:
    return (moment.astimezone(UTC) + rome_offset(moment)).date()


def week_start(moment: datetime) -> date:
    """Monday (Italian calendar) of the week containing `moment`: the admins think
    in local time, so an approval on Monday 00:30 Rome time belongs to the new
    week even though it is still Sunday in UTC."""
    local = _local_date(moment)
    return local - timedelta(days=local.weekday())


def week_start_instant(day: date) -> datetime:
    """The instant (UTC) at which the Italian calendar day `day` begins."""
    midnight_utc = datetime.combine(day, time.min, tzinfo=UTC)
    return midnight_utc - rome_offset(midnight_utc + timedelta(hours=12))


def _format_day_label(day: date) -> str:
    return f"{day.day:02d} {_MONTHS_IT[day.month]}"


def approval_time(quote: dict[str, Any]) -> datetime | None:
    """When the quote was approved (falls back to its last update)."""
    return _aware((quote.get("review") or {}).get("approved_at")) or _aware(quote.get("updated_at"))


def _strict_approval_time(quote: dict[str, Any]) -> datetime | None:
    """Explicit approval/send timestamp for honest response-time calculations (no fallback)."""
    return _aware((quote.get("review") or {}).get("approved_at")) or _aware(quote.get("sent_at"))


def _submission_time(quote: dict[str, Any]) -> datetime | None:
    return _aware(quote.get("submitted_at")) or _aware(quote.get("created_at")) or _aware(quote.get("updated_at"))


def _quote_age_hours(quote: dict[str, Any], now: datetime) -> float:
    started = _submission_time(quote)
    if started is None:
        return 0.0
    delta_hours = (now.astimezone(UTC) - started.astimezone(UTC)).total_seconds() / 3600.0
    return round(max(0.0, delta_hours), 1)


def _active_locked_by(quote: dict[str, Any], now: datetime) -> str | None:
    """Mirrors `admin_quotes.py` 30-minute review lease using `review.locked_at`."""
    review = quote.get("review") or {}
    locked_by = review.get("locked_by")
    if not isinstance(locked_by, str) or not locked_by:
        return None
    locked_at = _aware(review.get("locked_at"))
    if locked_at is None or (now.astimezone(UTC) - locked_at.astimezone(UTC)) >= LOCK_LEASE:
        return None
    return locked_by


def _has_active_followup(quote: dict[str, Any]) -> bool:
    """True when `client_followup` matches the quote's current version (matches `useDossierController`)."""
    followup = quote.get("client_followup")
    return isinstance(followup, dict) and followup.get("version") == quote.get("version")


def _room_summary(quote: dict[str, Any]) -> str:
    rooms = quote.get("rooms")
    if not isinstance(rooms, list):
        return ""
    names: list[str] = []
    for room in rooms:
        if not isinstance(room, dict):
            continue
        raw = room.get("room_label") or room.get("label") or room.get("room_type") or room.get("name")
        if isinstance(raw, str) and raw.strip():
            label = raw.strip()
            if label not in names:
                names.append(label)
    if len(names) > 3:
        return f"{', '.join(names[:3])} (+{len(names) - 3})"
    return ", ".join(names)


def weekly_buckets(approvals: list[datetime], now: datetime) -> list[WeeklyApprovals]:
    current = week_start(now)
    starts = [current - timedelta(weeks=w) for w in range(WEEKS - 1, -1, -1)]
    counts = dict.fromkeys(starts, 0)
    for moment in approvals:
        start = week_start(moment)
        if start in counts:
            counts[start] += 1
    return [WeeklyApprovals(week_start=s.isoformat(), approvals=n) for s, n in counts.items()]


def _period_cutoff(now: datetime, range_key: KpiRange) -> datetime | None:
    if range_key == "7d":
        return week_start_instant(_local_date(now) - timedelta(days=6))
    if range_key == "30d":
        return week_start_instant(_local_date(now) - timedelta(days=29))
    if range_key == "90d":
        return week_start_instant(_local_date(now) - timedelta(days=89))
    return None


def _build_series(period_quotes: list[dict[str, Any]], now: datetime, range_key: KpiRange) -> list[KpiSeriesPoint]:
    if range_key == "7d":
        today = _local_date(now)
        starts = [today - timedelta(days=d) for d in range(6, -1, -1)]
        bucket_fn = _local_date
    else:
        num_weeks = 5 if range_key == "30d" else (13 if range_key == "90d" else 12)
        current_week = week_start(now)
        starts = [current_week - timedelta(weeks=w) for w in range(num_weeks - 1, -1, -1)]
        bucket_fn = week_start

    submitted_counts: dict[date, int] = dict.fromkeys(starts, 0)
    approved_counts: dict[date, int] = dict.fromkeys(starts, 0)
    approved_totals: dict[date, list[Any]] = {s: [] for s in starts}

    for quote in period_quotes:
        status = quote.get("status")
        if status in ("pending_review", "in_review", "approved", "sent", "rejected"):
            sub_at = _submission_time(quote)
            if sub_at is not None:
                key = bucket_fn(sub_at)
                if key in submitted_counts:
                    submitted_counts[key] += 1
        if status in DECIDED_STATUSES:
            app_at = approval_time(quote)
            if app_at is not None:
                key = bucket_fn(app_at)
                if key in approved_counts:
                    approved_counts[key] += 1
                    approved_totals[key].append((quote.get("financials") or {}).get("grand_total") or 0)

    return [
        KpiSeriesPoint(
            bucket_start=s.isoformat(),
            label=_format_day_label(s),
            submitted_count=submitted_counts[s],
            approved_count=approved_counts[s],
            approved_value=sum_amounts(approved_totals[s]) if approved_totals[s] else Decimal("0.00"),
        )
        for s in starts
    ]


async def compute_kpis(db: Any, now: datetime, range_key: KpiRange = "30d") -> AdminKpis:
    legacy_cutoff = week_start_instant(week_start(now) - timedelta(weeks=WEEKS - 1))
    period_cutoff = _period_cutoff(now, range_key)

    open_query = (
        _quotes(db)
        .where(filter=FieldFilter("status", "in", OPEN_STATUSES))
        .order_by("updated_at", direction=Query.DESCENDING)
        .limit(OPEN_CAP + 1)
    )
    decided_query = (
        _quotes(db)
        .where(filter=FieldFilter("status", "in", DECIDED_STATUSES))
        .where(filter=FieldFilter("updated_at", ">=", legacy_cutoff))
        .order_by("updated_at", direction=Query.DESCENDING)
        .limit(APPROVALS_CAP)
    )
    period_query = _quotes(db)
    if period_cutoff is not None:
        period_query = period_query.where(filter=FieldFilter("updated_at", ">=", period_cutoff))
    period_query = period_query.order_by("updated_at", direction=Query.DESCENDING).limit(PERIOD_CAP + 1)

    async def read(query: Any) -> list[Any]:
        return [doc async for doc in query.stream()]

    counts, open_docs, decided_docs, period_docs, testimonials, gdpr_result = await asyncio.gather(
        asyncio.gather(*(_count_status(db, s) for s in STATUSES)),
        read(open_query),
        read(decided_query),
        read(period_query),
        testimonial_stats(db),
        read_gdpr_health(db),
    )

    truncated = len(open_docs) > OPEN_CAP
    open_pairs = [(doc, doc.to_dict() or {}) for doc in open_docs[:OPEN_CAP]]
    pending_value = sum_amounts(
        (quote.get("financials") or {}).get("grand_total") or 0 for _, quote in open_pairs
    )

    queue_items: list[PriorityQueueItem] = []
    sla_breaches = 0
    for doc, quote in open_pairs:
        age = _quote_age_hours(quote, now)
        breached = age >= SLA_HOURS
        if breached:
            sla_breaches += 1
        queue_items.append(
            PriorityQueueItem(
                project_id=doc.reference.parent.parent.id,
                quote_number=quote.get("quote_number"),
                client_display_name=(quote.get("client_snapshot") or {}).get("display_name"),
                status=str(quote.get("status") or "pending_review"),
                grand_total=to_cents((quote.get("financials") or {}).get("grand_total") or 0),
                age_hours=age,
                sla_breached=breached,
                has_followup=_has_active_followup(quote),
                locked_by=_active_locked_by(quote, now),
                room_summary=_room_summary(quote),
            )
        )
    queue_items.sort(key=lambda item: item.age_hours, reverse=True)
    priority_queue = queue_items[:PRIORITY_QUEUE_CAP]

    decided = [(doc, doc.to_dict() or {}) for doc in decided_docs]
    times = [t for _, quote in decided if (t := approval_time(quote)) is not None]
    latest = sorted(
        ((approval_time(quote), doc, quote) for doc, quote in decided),
        key=lambda row: row[0] or datetime.min.replace(tzinfo=UTC),
        reverse=True,
    )[:RECENT]
    recent = [
        RecentApproval(
            project_id=doc.reference.parent.parent.id,
            quote_number=quote.get("quote_number"),
            client_display_name=(quote.get("client_snapshot") or {}).get("display_name"),
            grand_total=to_cents((quote.get("financials") or {}).get("grand_total") or 0),
            approved_at=when,
        )
        for when, doc, quote in latest
    ]

    period_truncated = len(period_docs) > PERIOD_CAP
    period_quotes = [doc.to_dict() or {} for doc in period_docs[:PERIOD_CAP]]

    drafts = 0
    submitted = 0
    approved = 0
    sent = 0
    rejected = 0
    approved_amounts: list[Any] = []
    response_samples: list[float] = []
    room_counter: Counter[str] = Counter()
    photos = 0
    renders = 0
    videos = 0
    links = 0
    delivery_issues = 0

    for quote in period_quotes:
        status = quote.get("status")
        if status == "deleted":
            continue
        if status == "draft":
            drafts += 1
        elif status in ("pending_review", "in_review"):
            submitted += 1
        elif status == "approved":
            submitted += 1
            approved += 1
            approved_amounts.append((quote.get("financials") or {}).get("grand_total") or 0)
        elif status == "sent":
            submitted += 1
            approved += 1
            sent += 1
            approved_amounts.append((quote.get("financials") or {}).get("grand_total") or 0)
        elif status == "rejected":
            submitted += 1
            rejected += 1

        if status in DECIDED_STATUSES:
            sub_ts = _aware(quote.get("submitted_at"))
            app_ts = _strict_approval_time(quote)
            if sub_ts is not None and app_ts is not None:
                diff_h = (app_ts.astimezone(UTC) - sub_ts.astimezone(UTC)).total_seconds() / 3600.0
                if diff_h >= 0:
                    response_samples.append(diff_h)

        if quote.get("delivery_status") in DELIVERY_ISSUE_STATUSES:
            delivery_issues += 1

        rooms = quote.get("rooms")
        if isinstance(rooms, list):
            for room in rooms:
                if isinstance(room, dict):
                    rtype = room.get("room_type") or room.get("room_label") or room.get("label")
                    if isinstance(rtype, str) and rtype.strip():
                        room_counter[rtype.strip()] += 1

        media = quote.get("media")
        if isinstance(media, list):
            for item in media:
                if not isinstance(item, dict):
                    continue
                kind = str(item.get("kind") or "").lower()
                if kind in ("photo", "input_photo"):
                    photos += 1
                elif kind == "render":
                    renders += 1
                elif kind == "video":
                    videos += 1
                elif kind in ("link", "external_link"):
                    links += 1

    approved_value = sum_amounts(approved_amounts) if approved_amounts else Decimal("0.00")
    median_response_hours = round(statistics.median(response_samples), 1) if response_samples else None
    conversion_rate = round((approved / submitted) * 100.0, 1) if submitted > 0 else None

    room_distribution = [
        RoomDistributionItem(room_type=rtype, count=cnt)
        for rtype, cnt in sorted(room_counter.items(), key=lambda pair: (-pair[1], pair[0]))[:ROOMS_CAP]
    ]

    erasure_counts, last_run = gdpr_result
    gdpr_health = GdprHealth(
        incomplete_erasure_jobs=erasure_counts.running + erasure_counts.failed,
        last_lifecycle_run_at=last_run.ran_at if last_run else None,
        last_lifecycle_status=last_run.status if last_run else None,
    )

    return AdminKpis(
        by_status=dict(zip(STATUSES, counts, strict=True)),
        pending_value=pending_value,
        pending_truncated=truncated,
        weekly_approvals=weekly_buckets(times, now),
        recent_approvals=recent,
        testimonials=testimonials,
        generated_at=now,
        range=range_key,
        approved_value=approved_value,
        median_response_hours=median_response_hours,
        conversion_rate=conversion_rate,
        sla_breaches_48h=sla_breaches,
        period_truncated=period_truncated,
        funnel=QuoteFunnel(
            drafts=drafts,
            submitted=submitted,
            approved=approved,
            sent=sent,
            rejected=rejected,
        ),
        series=_build_series(period_quotes, now, range_key),
        room_distribution=room_distribution,
        media_activity=MediaActivity(photos=photos, renders=renders, videos=videos, links=links),
        priority_queue=priority_queue,
        delivery_issues_count=delivery_issues,
        gdpr_health=gdpr_health,
    )
