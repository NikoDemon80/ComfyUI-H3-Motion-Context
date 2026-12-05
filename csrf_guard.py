"""Same-origin gate for mutating Motion Context HTTP routes.

The Comfy Registry flags unauthenticated POST/DELETE that write or delete
files as CSRF-forgeable (policy-v0.2 UNAUTHENTICATED_SIDE_EFFECT). ComfyUI's
own loopback Origin/Host middleware is not part of this pack, so the
clear-latents handler must check the request itself.

A same-origin UI fetch sends Origin matching Host. A cross-site form POST
sends a different Origin, or Origin: null from a sandboxed iframe.

ComfyUI reached over https or through a proxy (RunPod, a tunnel, a
reverse proxy) is still the same site, and has to pass:

    Sec-Fetch-Site   modern browsers say whether a request comes from the
                     page's own site, and a web page cannot change it, so
                     "same-origin" is accepted and "cross-site" refused
                     before anything else is looked at.
    ports            a Host without a port means the default port of the
                     scheme the browser used, so https://name and Host
                     "name" match (it used to read Host as port 80, and
                     every request over https was refused).
    proxies          a proxy that rewrites Host to its own target leaves
                     the address the browser used in X-Forwarded-Host;
                     the Origin may match either.
"""

from functools import wraps
from urllib.parse import urlparse, urlsplit

from aiohttp import web

_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_DEFAULT_PORT = {"https": 443, "wss": 443, "http": 80, "ws": 80}


def _origin_parts(value):
    """(hostname, port, scheme) of an Origin or Referer, or ("", None,
    None)."""
    raw = (value or "").strip()
    if not raw or raw.lower() == "null":
        return "", None, None
    parsed = urlparse(raw)
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return "", None, None
    scheme = (parsed.scheme or "http").lower()
    try:
        port = parsed.port
    except ValueError:
        return "", None, None
    if port is None:
        port = _DEFAULT_PORT.get(scheme, 80)
    return hostname, port, scheme


def _host_parts(host_header):
    """(hostname, port or None) of a Host header; None when it names no
    port, so the scheme the browser used decides."""
    parsed = urlsplit("//" + (host_header or "").strip().lower())
    hostname = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        return "", None
    return hostname, port


def _same(origin, host_header):
    oh, op, scheme = origin
    hh, hp = _host_parts(host_header)
    if not hh or hh != oh:
        return False
    if hp is None:
        hp = _DEFAULT_PORT.get(scheme, 80)
    return hp == op


def reject_csrf(request):
    """Return a 403 response if this mutating request is not same-origin."""
    if request.method not in _MUTATING:
        return None

    site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site == "cross-site":
        return web.json_response(
            {"error": "Cross-site request blocked."}, status=403)
    if site == "same-origin":
        return None

    host = (request.headers.get("Host") or "").strip()
    if not _host_parts(host)[0]:
        return web.json_response({"error": "Missing Host."}, status=403)

    origin_raw = (request.headers.get("Origin") or "").strip()
    origin = _origin_parts(origin_raw)
    if not origin[0]:
        origin_raw = (request.headers.get("Referer") or "").strip()
        origin = _origin_parts(origin_raw)
        if not origin[0]:
            return web.json_response(
                {"error": "Missing Origin. Same-origin UI requests send it."},
                status=403,
            )

    forwarded = [h.strip() for h in (
        request.headers.get("X-Forwarded-Host") or "").split(",")
        if h.strip()]
    if _same(origin, host) or any(_same(origin, h) for h in forwarded[:1]):
        return None
    return web.json_response(
        {"error": "Origin does not match Host (Origin %s, Host %s%s). If "
                  "ComfyUI is behind a proxy, it has to pass the browser's "
                  "address on as Host or X-Forwarded-Host."
                  % (origin_raw, host, ", X-Forwarded-Host %s" % forwarded[0]
                     if forwarded else "")},
        status=403)


def require_same_origin(handler):
    """Decorator: reject CSRF-forgeable unauthenticated POST/DELETE."""
    @wraps(handler)
    async def wrapped(request):
        blocked = reject_csrf(request)
        if blocked is not None:
            return blocked
        return await handler(request)
    return wrapped
