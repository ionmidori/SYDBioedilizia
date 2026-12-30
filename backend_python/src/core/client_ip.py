"""The caller's IP, from X-Forwarded-For, only where it can be trusted (SYD-SEC-06).

Cloud Run's ingress is public: the backend is reachable on *.run.app without
going through Vercel. Google's front end APPENDS the address it received the
connection from to X-Forwarded-For, so:

- through Vercel: ``<client>, <vercel egress>``. Vercel sets the first value
  itself (a browser cannot choose it) and proves it is Vercel with the shared
  EDGE_PROXY_SECRET header;
- called directly: ``<anything the caller wrote>, <caller>``. Only the last
  value is real.

So the first value is trusted only with the right secret; otherwise the last
one is used. While EDGE_PROXY_SECRET is not configured on the backend the old
behaviour stays (first value, ``legacy``), so the code can ship before the
secret exists on both sides.

Rotation: put the new value in EDGE_PROXY_SECRET and the old one in
EDGE_PROXY_SECRET_PREVIOUS, change Vercel, then drop the previous one. A
mismatch is not harmless: every site request would fall to the last hop,
Vercel's egress, and share one bucket - hence the warning in the logs.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from pydantic import SecretStr

from src.core.config import settings

if TYPE_CHECKING:
    from starlette.requests import Request

logger = logging.getLogger(__name__)

EDGE_SECRET_HEADER = "x-syd-edge-secret"
EDGE_SECRET_HEADER_BYTES = b"x-syd-edge-secret"
_MAX_SECRET_LENGTH = 256


class EdgeSecretVerdict(StrEnum):
    VALID = "valid"
    MISSING = "missing"
    INVALID = "invalid"
    DUPLICATE = "duplicate"
    MISCONFIGURED = "misconfigured"


class IpSource(StrEnum):
    EDGE = "edge"  # first hop, vouched for by Vercel's secret
    PEER = "peer"  # last hop, appended by Google's front end
    LEGACY = "legacy"  # first hop, secret not configured on the backend
    NONE = "none"  # no usable X-Forwarded-For


@dataclass(frozen=True, slots=True)
class ClientIp:
    ip: str | None
    source: IpSource


def _clean(secret: SecretStr | None) -> str | None:
    value = secret.get_secret_value().strip() if secret is not None else ""
    return value or None


def _configured_secrets() -> tuple[str, ...]:
    """Current secret first, then the previous one during a rotation. Values
    read from Secret Manager often end with a newline, a header never does."""
    current = _clean(settings.EDGE_PROXY_SECRET)
    if not current:
        return ()
    previous = _clean(settings.EDGE_PROXY_SECRET_PREVIOUS)
    return (current, previous) if previous else (current,)


def _valid_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def _has_control_bytes(raw: bytes) -> bool:
    return any(b < 0x20 or b == 0x7F for b in raw)


def _has_control_chars(text: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in text)


def single_edge_secret(values: Sequence[str]) -> str | None:
    """Return the lone header value, or None when absent or duplicated."""
    return values[0] if len(values) == 1 else None


def _extract_edge_secret_header(
    raw_headers: Sequence[tuple[bytes, bytes]],
) -> tuple[EdgeSecretVerdict | None, str | None]:
    """Extract and validate the syntactic shape of X-SYD-Edge-Secret from raw ASGI headers.

    Returns ``(None, decoded_value)`` when exactly one well-formed UTF-8 value is
    present, or ``(verdict, None)`` for MISSING / DUPLICATE / INVALID.
    """
    values = [value for name, value in raw_headers if name.lower() == EDGE_SECRET_HEADER_BYTES]
    if not values:
        return EdgeSecretVerdict.MISSING, None
    if len(values) > 1:
        return EdgeSecretVerdict.DUPLICATE, None

    raw_value = values[0]
    if not raw_value or len(raw_value) > _MAX_SECRET_LENGTH or _has_control_bytes(raw_value):
        return EdgeSecretVerdict.INVALID, None
    try:
        return None, raw_value.decode("utf-8")
    except UnicodeDecodeError:
        return EdgeSecretVerdict.INVALID, None


def single_edge_secret_bytes(raw_headers: Sequence[tuple[bytes, bytes]]) -> str | None:
    """Extract a lone, well-formed X-SYD-Edge-Secret header from raw ASGI headers."""
    _, decoded = _extract_edge_secret_header(raw_headers)
    return decoded


def _secret_matches(presented: str | None, expected: tuple[str, ...]) -> bool:
    if not presented or len(presented) > _MAX_SECRET_LENGTH or _has_control_chars(presented):
        return False
    given = presented.strip().encode("utf-8")
    # Every candidate is compared, so the time does not tell which one matched.
    matches = [hmac.compare_digest(given, secret.encode("utf-8")) for secret in expected]
    return any(matches)


def verify_edge_secret_headers(
    raw_headers: Sequence[tuple[bytes, bytes]],
    *,
    expected_secrets: Callable[[], tuple[str, ...]] = _configured_secrets,
) -> EdgeSecretVerdict:
    """Verify X-SYD-Edge-Secret on raw ASGI headers (constant-time, dual-secret).

    Rejects missing, duplicate, overlong, non-UTF-8 and control-character values,
    and returns MISCONFIGURED when no edge secret is configured on the backend.
    """
    expected = expected_secrets()
    if not expected:
        return EdgeSecretVerdict.MISCONFIGURED

    error_verdict, presented = _extract_edge_secret_header(raw_headers)
    if error_verdict is not None:
        return error_verdict

    return EdgeSecretVerdict.VALID if _secret_matches(presented, expected) else EdgeSecretVerdict.INVALID


def resolve_client_ip(
    forwarded_for: str | None,
    edge_secret: str | None,
    *,
    expected_secrets: Callable[[], tuple[str, ...]] = _configured_secrets,
    allow_legacy: bool = True,
) -> ClientIp:
    """Pick the client IP from X-Forwarded-For and the edge secret header.

    ``forwarded_for`` must hold every X-Forwarded-For header joined with
    commas: with two headers, reading only one could hand the caller the hop
    it wrote instead of the one Google appended.

    Pass ``allow_legacy=False`` for direct server-to-server routes (e.g.
    ``/internal/lifecycle/run``) that must always use the last hop (``PEER``)
    and never fall back to the spoofable first hop (``LEGACY``) when
    ``EDGE_PROXY_SECRET`` is unset.
    """
    hops = [hop.strip() for hop in (forwarded_for or "").split(",") if hop.strip()]
    if not hops:
        return _seen(ClientIp(None, IpSource.NONE))

    expected = expected_secrets()
    if not expected:
        if allow_legacy:
            return _seen(ClientIp(_valid_ip(hops[0]), IpSource.LEGACY))
        return _seen(ClientIp(_valid_ip(hops[-1]), IpSource.PEER))

    if _secret_matches(edge_secret, expected) and (ip := _valid_ip(hops[0])):
        return _seen(ClientIp(ip, IpSource.EDGE))

    if edge_secret:
        _warn_wrong_secret()
    return _seen(ClientIp(_valid_ip(hops[-1]), IpSource.PEER))


_warned_wrong_secret = False


def _warn_wrong_secret() -> None:
    """Once per instance: a wrong secret is either a guess or a Vercel and
    Cloud Run pair out of step (rotation, an environment without the value),
    which would put every site visitor in one bucket."""
    global _warned_wrong_secret
    if not _warned_wrong_secret:
        _warned_wrong_secret = True
        logger.warning("edge_secret_mismatch", extra={"event": "edge_secret_mismatch"})


# One IPv6 customer usually holds a whole /64: counting single addresses would
# give a guest billions of fresh allowances.
_IPV6_NETWORK_PREFIX = 64


def guest_network_key(
    forwarded_for: str | None,
    edge_secret: str | None,
    *,
    expected_secrets: Callable[[], tuple[str, ...]] = _configured_secrets,
) -> str | None:
    """An opaque key for the caller's network, for the guest allowance shared
    by a network (SYD-SEC-06), or None when the IP cannot be trusted: no secret
    configured (``legacy``: any caller could pick it) or no usable address.

    The key is an HMAC of the address (IPv6: its /64) under the current edge
    secret, so the quota documents never hold an IP and the IPv4 space cannot
    be hashed back. Rotating the secret starts every network's day afresh.
    """
    secrets = expected_secrets()
    if not secrets:
        return None
    client = resolve_client_ip(forwarded_for, edge_secret, expected_secrets=lambda: secrets)
    if client.ip is None or client.source not in (IpSource.EDGE, IpSource.PEER):
        return None
    address = ipaddress.ip_address(client.ip)
    network = (
        str(ipaddress.ip_network(f"{address}/{_IPV6_NETWORK_PREFIX}", strict=False))
        if address.version == 6
        else str(address)
    )
    digest = hmac.new(secrets[0].encode("utf-8"), network.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"net_{digest[:32]}"


def request_guest_network_key(request: Request) -> str | None:
    """`guest_network_key` for a request: every X-Forwarded-For header joined."""
    return guest_network_key(
        ",".join(request.headers.getlist("x-forwarded-for")) or None,
        single_edge_secret(request.headers.getlist(EDGE_SECRET_HEADER)),
    )


_logged_sources: set[IpSource] = set()


def _seen(result: ClientIp) -> ClientIp:
    """Log each source once per instance: enough to check the rollout in the
    logs (``edge`` expected for site traffic), never the address itself."""
    if result.source not in _logged_sources:
        _logged_sources.add(result.source)
        logger.info("client_ip_source", extra={"event": "client_ip_source", "ip_source": result.source.value})
    return result
