"""The register of what the client asked for in a room (`RoomInterventionSpec.client_requests`).

It only records: no line, quantity or amount is computed from it. The model reads
the latest messages, not the whole chat: a limit said long ago ("non spostare gli
scarichi") stays until the client says something else about it. Pure: no I/O.
"""
import logging
from collections.abc import Iterable, Sequence

from src.schemas.intervention_spec import CLIENT_REQUESTS_MAX, ClientRequest, RoomInterventionSpec

logger = logging.getLogger(__name__)


def _subject(request: ClientRequest) -> tuple[str, str]:
    """What a request is about: its element or, for "altro", its own words."""
    return request.element, request.words.casefold() if request.element == "altro" else ""


def _distinct(requests: Iterable[ClientRequest]) -> list[ClientRequest]:
    unique: dict[tuple[str, str, str], ClientRequest] = {}
    for request in requests:
        unique.setdefault((request.intent, request.element, request.words.casefold()), request)
    return list(unique.values())


def merge_requests(stored: Sequence[ClientRequest], fresh: Sequence[ClientRequest]) -> list[ClientRequest]:
    """The register after a new analysis: its works, its limits, and the stored limits
    the client said nothing new about.

    A work already in the register is no news: repeated without its limit ("dipingi
    le pareti", once "ma non quella in pietra"), it does not cancel it."""
    known_works = {_subject(r) for r in stored if r.intent == "do"}
    news = {_subject(r) for r in fresh if r.intent != "do" or _subject(r) not in known_works}
    merged = _distinct([
        *(r for r in fresh if r.intent != "do"),
        *(r for r in stored if r.intent != "do" and _subject(r) not in news),
        *(r for r in fresh if r.intent == "do"),
    ])
    if len(merged) > CLIENT_REQUESTS_MAX:
        logger.warning(
            "[ClientRequests] Register over its bound: the last entries are cut.",
            extra={"cut": len(merged) - CLIENT_REQUESTS_MAX},
        )
    return merged[:CLIENT_REQUESTS_MAX]


def without_requests(spec: RoomInterventionSpec) -> RoomInterventionSpec:
    """The spec with an empty register."""
    return spec.model_copy(update={"client_requests": []})
