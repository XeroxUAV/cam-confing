"""Same-origin protection for browser-initiated camera control requests.

This is not authentication: the camera service is intended for a trusted LAN.
Non-browser API and Pi-agent clients typically send no Origin header.
"""

from urllib.parse import urlsplit

from fastapi import HTTPException, Request, status


def is_origin_allowed(origin: str | None, host: str | None) -> bool:
    """Accept requests with no Origin, or HTTP(S) origins matching the Host."""
    if origin is None:
        return True
    try:
        parsed = urlsplit(origin)
        return (
            parsed.scheme in {"http", "https"}
            and parsed.netloc.lower() == (host or "").lower()
            and not parsed.username
            and not parsed.password
            and parsed.path in {"", "/"}
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


def enforce_http_origin(request: Request) -> None:
    """Reject cross-origin writes, while permitting command-line clients."""
    if not is_origin_allowed(
        request.headers.get("origin"), request.headers.get("host")
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="درخواست از مبدأ غیرمجاز مسدود شد.",
        )
