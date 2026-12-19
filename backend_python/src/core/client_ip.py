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
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from pydantic import SecretStr

from src.core.config import settings

if TYPE_CHECKING:
    from starlette.requests import Request

logger = logging.getLogger(__name__)

EDGE_SECRET_HEADER = "x-syd-edge-secret"
_MAX_SECRET_LENGTH = 256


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


def _secret_matches(presented: str | None, expected: tuple[str, ...]) -> bool:
    if not presented or len(presented) > _MAX_SECRET_LENGTH:
        return False
    given = presented.strip().encode("utf-8")
    # Every candidate is compared, so the time does not tell which one matched.
    matches = [hmac.compare_digest(given, secret.encode("utf-8")) for secret in expected]
    return any(matches)


def resolve_client_ip(
    forwarded_for: str | None,
    edge_secret: str | None,
    *,
    expected_secrets: Callable[[], tuple[str, ...]] = _configured_secrets,
) -> ClientIp:
    """Pick the client IP from X-Forwarded-For and the edge secret header.

    ``forwarded_for`` must hold every X-Forwarded-For header joined with
    commas: with two headers, reading only one could hand the caller the hop
    it wrote instead of the one Google appended.
    """
    hops = [hop.strip() for hop in (forwarded_for or "").split(",") if hop.strip()]
    if not hops:
        return _seen(ClientIp(None, IpSource.NONE))

    expected = expected_secrets()
    if not expected:
        return _seen(ClientIp(_valid_ip(hops[0]), IpSource.LEGACY))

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
    configured (``legacy``: any caller could pick it), a wrong secret sent, or
    no usable address.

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
    if client.source is IpSource.PEER and edge_secret:
        # A secret was sent but did not match: Vercel and Cloud Run out of step
        # (rotation, one environment without the value), and the last hop is
        # Vercel's egress, shared by every visitor. Counting it would lock all
        # the site's guests out for a day; the per-uid allowance still holds.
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
        request.headers.get(EDGE_SECRET_HEADER),
    )


_logged_sources: set[IpSource] = set()


def _seen(result: ClientIp) -> ClientIp:
    """Log each source once per instance: enough to check the rollout in the
    logs (``edge`` expected for site traffic), never the address itself."""
    if result.source not in _logged_sources:
        _logged_sources.add(result.source)
        logger.info("client_ip_source", extra={"event": "client_ip_source", "ip_source": result.source.value})
    return result
