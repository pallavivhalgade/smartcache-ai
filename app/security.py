"""Local service authentication; one credential belongs to one server tenant."""

from collections import deque
import hashlib
import os
import secrets
from threading import Lock
from time import monotonic

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


bearer = HTTPBearer(auto_error=False)
_requests = deque()
_lock = Lock()


def reset_limiter():
    """Clear process-local state when starting a fresh test/server lifecycle."""
    with _lock:
        _requests.clear()


def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    """Check the service key before any database or paid provider operation."""
    expected = os.getenv("SMARTCACHE_API_KEY", "")
    if len(expected) < 32:
        raise HTTPException(503, "Service authentication is not configured.")
    if credentials is None or not secrets.compare_digest(
        hashlib.sha256(credentials.credentials.encode()).digest(),
        hashlib.sha256(expected.encode()).digest(),
    ):
        raise HTTPException(401, "A valid service credential is required.",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        limit = int(os.getenv("REQUESTS_PER_MINUTE", "60"))
        if not 1 <= limit <= 10000:
            raise ValueError
    except ValueError:
        raise HTTPException(503, "Request limit configuration is invalid.") from None
    now = monotonic()
    with _lock:
        while _requests and _requests[0] <= now - 60:
            _requests.popleft()
        if len(_requests) >= limit:
            raise HTTPException(429, "Request limit reached. Please try again later.",
                                headers={"Retry-After": "60"})
        _requests.append(now)


class BodyLimitMiddleware:
    """Bound actual received bytes, including requests without Content-Length."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from starlette.responses import JSONResponse

        messages, size = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            if size > 16384:
                return await JSONResponse({"detail": "Request body is too large."}, 413)(scope, receive, send)
            messages.append(message)
            if not message.get("more_body", False):
                break
        async def replay():
            return messages.pop(0) if messages else await receive()
        async def safe_send(message):
            if message["type"] == "http.response.start":
                policy = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
                # Preserve FastAPI's pre-existing generated documentation. Only
                # these reference pages need its standard CDN and inline bootstrap.
                if scope.get("path") in ("/docs", "/redoc"):
                    policy = "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
                message["headers"] += [
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"content-security-policy", policy.encode()),
                ]
            await send(message)
        await self.app(scope, replay, safe_send)
