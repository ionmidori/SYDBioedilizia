"""SYD-SEC-09: the backend CSP loads no image from an outside host.

Shared Storage hosts serve any bucket (including one a third party logs), and
the backend serves JSON, never a page with images.
"""
from src.middleware.security_headers import _SECURITY_HEADERS


def _csp() -> str:
    return dict(_SECURITY_HEADERS)[b"content-security-policy"].decode()


def test_img_src_has_no_outside_host() -> None:
    img_src = next(d for d in _csp().split(";") if d.strip().startswith("img-src"))
    assert img_src.split() == ["img-src", "'self'", "data:"]


def test_default_src_stays_none() -> None:
    assert "default-src 'none'" in _csp()
