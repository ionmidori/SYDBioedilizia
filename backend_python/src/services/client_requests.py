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


def _wording(request: ClientRequest) -> tuple[str, str]:
    return request.element, request.words.casefold()


def _distinct(requests: Iterable[ClientRequest]) -> list[ClientRequest]:
    unique: dict[tuple[str, ...], ClientRequest] = {}
    for request in requests:
        unique.setdefault((request.intent, *_wording(request)), request)
    return list(unique.values())


def constraints(requests: Iterable[ClientRequest]) -> list[ClientRequest]:
    """The limits among the requests: what to keep, not to touch, or to do only in part."""
    return [r for r in requests if r.intent != "do"]


def merge_requests(stored: Sequence[ClientRequest], fresh: Sequence[ClientRequest]) -> list[ClientRequest]:
    """The register after a new analysis: its works, its limits, and the stored limits
    the client did not lift: a new work on their element does, another limit does not
    (it may be about another door of the room), unless it says the same words.

    A work already in the register is no news: repeated without its limit ("dipingi
    le pareti", once "ma non quella in pietra"), it does not cancel it. So the work of
    a stored limit stays too when the analysis skips it: repeated later, it is no news."""
    known_works = {_subject(r) for r in stored if r.intent == "do"}
    limited = {_subject(r) for r in constraints(stored)}
    works = {_subject(r) for r in fresh if r.intent == "do"}
    restated = {_wording(r) for r in constraints(fresh)}
    merged = _distinct([
        *constraints(fresh),
        *(r for r in constraints(stored) if _subject(r) not in works - known_works and _wording(r) not in restated),
        *(r for r in fresh if r.intent == "do"),
        *(r for r in stored if r.intent == "do" and _subject(r) in limited - works),
    ])
    if len(merged) > CLIENT_REQUESTS_MAX:
        logger.warning(
            "[ClientRequests] Register over its bound: the last entries are cut.",
            extra={"cut": len(merged) - CLIENT_REQUESTS_MAX},
        )
    return merged[:CLIENT_REQUESTS_MAX]


def with_constraints(spec: RoomInterventionSpec, fresh: Sequence[ClientRequest]) -> RoomInterventionSpec:
    """The spec with the new limits alone, when the works of their analysis are not saved
    on it: its works, in the register too, stay as they are."""
    works = [r for r in spec.client_requests if r.intent == "do"]
    return spec.model_copy(update={
        "client_requests": merge_requests(spec.client_requests, [*constraints(fresh), *works]),
    })


def without_requests(spec: RoomInterventionSpec) -> RoomInterventionSpec:
    """The spec with an empty register."""
    return spec.model_copy(update={"client_requests": []})
