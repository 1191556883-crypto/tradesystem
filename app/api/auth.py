"""Write authentication. The secret lives in the environment, never in the repo.

GET routes stay open. PUT /api/params, POST /api/scan, POST /api/taken-buys,
and DELETE /api/taken-buys/{symbol} require HTTP Basic credentials. If either
AUTH_USERNAME or AUTH_PASSWORD is missing, those writes fail closed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging

from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)

_UNAUTHORIZED = "Unauthorized"
_AUTHENTICATE = 'Basic realm="a-share-discipline-alerts"'


def require_writer(request: Request) -> None:
    """Reject a state-changing call that is not logged in. Nothing is written."""
    settings = request.app.state.engine.settings
    if not settings.auth_configured:
        _reject(request, configured=False)
    parsed = _parse_basic(request.headers.get("authorization"))
    if parsed is None or not _credentials_match(
        parsed[0],
        parsed[1],
        settings.auth_username,
        settings.auth_password,
    ):
        _reject(request, configured=True)


def _reject(request: Request, *, configured: bool) -> None:
    # The header and the secret stay out of the log and out of the response.
    if configured:
        logger.warning("Rejected %s %s: write authentication failed", request.method, request.url.path)
    else:
        logger.warning("Rejected %s %s: write authentication is not configured", request.method, request.url.path)
    raise HTTPException(
        status_code=401,
        detail=_UNAUTHORIZED,
        headers={"WWW-Authenticate": _AUTHENTICATE},
    )


def _parse_basic(header: str | None) -> tuple[str, str] | None:
    if not header:
        return None
    scheme, _, param = header.partition(" ")
    if scheme.lower() != "basic" or not param.strip():
        return None
    token = param.strip()
    token += "=" * (-len(token) % 4)
    try:
        text = base64.b64decode(token, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    username, separator, password = text.partition(":")
    if not separator:
        return None
    return username, password


def _credentials_match(username: str, password: str, expected_user: str, expected_password: str) -> bool:
    user_ok = _same(username, expected_user)
    password_ok = _same(password, expected_password)
    return user_ok and password_ok


def _same(left: str, right: str) -> bool:
    return hmac.compare_digest(
        hashlib.sha256(left.encode("utf-8")).digest(),
        hashlib.sha256(right.encode("utf-8")).digest(),
    )
