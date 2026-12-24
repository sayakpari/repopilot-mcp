"""Streamable HTTP app for the public demo.

Layers, outermost first:
1. RateLimitMiddleware  - per-client and global requests/minute on /mcp (429 + Retry-After).
2. The SDK's Starlette app - request-size limit (413) and Host/Origin checks (421/403) on /mcp.
3. /health - a fixed {"status": "ok"}; it reveals no configuration.
"""

from __future__ import annotations

import json
import logging
import math
import time
from collections import deque
from collections.abc import Callable

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from repopilot.audit import current_client
from repopilot.config import Settings

logger = logging.getLogger(__name__)

MCP_PATH = "/mcp"
WINDOW_SECONDS = 60.0
MAX_TRACKED_CLIENTS = 10_000
LOCAL_HOSTS = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
LOCAL_ORIGINS = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]


class SlidingWindowLimiter:
    """Allows `limit` events per `window` seconds for each key. Memory is bounded."""

    def __init__(
        self,
        limit: int,
        window: float = WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.limit = limit
        self.window = window
        self.clock = clock
        self._events: dict[str, deque[float]] = {}

    def hit(self, key: str) -> float:
        """Record one event. Returns 0 if allowed, otherwise seconds until the next is allowed."""
        now = self.clock()
        events = self._events.get(key)
        if events is None:
            if len(self._events) >= MAX_TRACKED_CLIENTS:
                self._prune(now)
            events = self._events.setdefault(key, deque())
        while events and now - events[0] >= self.window:
            events.popleft()
        if len(events) >= self.limit:
            return max(0.0, self.window - (now - events[0]))
        events.append(now)
        return 0.0

    def _prune(self, now: float) -> None:
        stale = [k for k, ev in self._events.items() if not ev or now - ev[-1] >= self.window]
        for k in stale:
            del self._events[k]
        if len(self._events) >= MAX_TRACKED_CLIENTS:  # still full: drop the oldest half
            for k in list(self._events)[: MAX_TRACKED_CLIENTS // 2]:
                del self._events[k]


def client_key(scope: Scope, header: str) -> str:
    if header:
        for name, value in scope.get("headers") or []:
            if name.decode("latin-1").lower() == header:
                return value.decode("latin-1").split(",")[0].strip()[:64] or "unknown"
    client = scope.get("client")
    return client[0] if client else "unknown"


class RateLimitMiddleware:
    def __init__(
        self, app: ASGIApp, settings: Settings, clock: Callable[[], float] = time.monotonic
    ):
        self.app = app
        self.header = settings.client_ip_header
        self.per_client = SlidingWindowLimiter(settings.rate_limit_per_minute, clock=clock)
        self.global_ = SlidingWindowLimiter(settings.global_rate_limit_per_minute, clock=clock)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith(MCP_PATH):
            await self.app(scope, receive, send)
            return
        key = client_key(scope, self.header)
        wait = self.per_client.hit(key) or self.global_.hit("*")
        if wait:
            seconds = max(1, math.ceil(wait))
            logger.info("rate limit hit, retry in %ss", seconds)
            body = {"error": "rate_limited", "message": f"Too many requests. Retry in {seconds} s."}
            response = JSONResponse(body, status_code=429, headers={"Retry-After": str(seconds)})
            await response(scope, receive, send)
            return
        token = current_client.set(key)
        try:
            await self.app(scope, receive, send)
        finally:
            current_client.reset(token)


def build_http_app(server: MCPServer, settings: Settings) -> ASGIApp:
    @server.custom_route("/health", methods=["GET"], include_in_schema=False)
    async def health(_request: Request) -> JSONResponse:
        # Deliberately fixed: no version, repositories, token state or settings.
        return JSONResponse({"status": "ok"})

    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[*settings.allowed_hosts, *LOCAL_HOSTS],
        allowed_origins=[*settings.allowed_origins, *LOCAL_ORIGINS],
    )
    app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        json_response=True,
        stateless_http=True,  # no server-side sessions: survives restarts and spin-down
        max_request_body_size=settings.max_request_body_bytes,
        transport_security=security,
        host=settings.host,
    )
    return RateLimitMiddleware(app, settings)


def describe_limits(settings: Settings) -> str:
    """Safe to log: numbers only, no hosts or repositories."""
    return json.dumps(
        {
            "per_client_per_minute": settings.rate_limit_per_minute,
            "global_per_minute": settings.global_rate_limit_per_minute,
            "max_request_bytes": settings.max_request_body_bytes,
            "cache_seconds": settings.cache_ttl_seconds,
        }
    )
