"""
Shared slowapi Limiter instance.

Import this in main.py AND in every router that needs rate limiting,
so they all share the same limiter registered in app.state.limiter.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from src.core.client_ip import EDGE_SECRET_HEADER, resolve_client_ip, single_edge_secret

if TYPE_CHECKING:
    from starlette.requests import Request


def _client_key(request: Request) -> str:
    """Rate-limit key resolver (hardened — L-1, SYD-SEC-06).

    Priority:
      1. Authenticated user id (set on request.state by verify_token). Keying by
         identity is robust to NAT/shared IPs and to X-Forwarded-For spoofing.
      2. The client IP from X-Forwarded-For, chosen by src/core/client_ip.py:
         the hop Vercel set when it proves itself with the edge secret, else the
         hop Google's front end appended. On Cloud Run the direct peer
         (request.client.host) is the front end — identical for every user.
      3. get_remote_address() as a last resort.
    """
    uid = getattr(request.state, "uid", None)
    if uid:
        return f"uid:{uid}"

    client = resolve_client_ip(
        ",".join(request.headers.getlist("x-forwarded-for")) or None,
        single_edge_secret(request.headers.getlist(EDGE_SECRET_HEADER)),
    )
    if client.ip:
        return f"ip:{client.ip}"

    return f"ip:{get_remote_address(request)}"


def peer_client_key(request: Request) -> str:
    """Rate-limit key for direct server-to-server endpoints (e.g. Cloud Scheduler).

    Always uses the last X-Forwarded-For hop (``PEER``, appended by Google's
    front end) and never falls back to the spoofable first hop (``LEGACY``),
    even when ``EDGE_PROXY_SECRET`` is unset.
    """
    client = resolve_client_ip(
        ",".join(request.headers.getlist("x-forwarded-for")) or None,
        None,
        allow_legacy=False,
    )
    if client.ip:
        return f"ip:{client.ip}"

    return f"ip:{get_remote_address(request)}"


limiter = Limiter(key_func=_client_key)


def charge_extra(request: Request, endpoint_key: str, cost: int) -> None:
    """Consume `cost` extra hits of every limit declared on `endpoint_key`
    ("module.function", the key slowapi registers routes under), with the same
    key and scope slowapi uses, so the charge lands on the caller's own bucket.

    Raises RateLimitExceeded when the bucket is exhausted.
    """
    for lim in limiter._route_limits.get(endpoint_key, []):
        scope = lim.scope or endpoint_key
        if lim.per_method:
            scope += f":{request.method}"
        if not limiter.limiter.hit(lim.limit, lim.key_func(request), scope, cost=cost):
            raise RateLimitExceeded(lim)
