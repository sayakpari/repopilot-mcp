"""A small, read-only async GitHub REST client.

Design rules:
- Only GET exists. There is no generic `request()` method, so no code path can write to GitHub.
- Every request has a timeout. Network errors and 5xx are retried at most MAX_RETRIES times with
  growing waits. Rate limits are not retried blindly: a short wait is honoured, a long wait is
  reported to the caller.
- Errors become small typed exceptions with short messages. The token and headers are never
  logged or put in a message.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from repopilot import __version__
from repopilot.config import (
    GITHUB_API_URL,
    GITHUB_API_VERSION,
    MAX_RATE_LIMIT_WAIT_SECONDS,
    MAX_RETRIES,
    REQUEST_TIMEOUT_SECONDS,
)

logger = logging.getLogger(__name__)

# Waits before retry 1, 2, 3 (seconds). Increasing, as the spec requires.
BACKOFF_SECONDS = (0.5, 1.0, 2.0)
# GitHub asks clients to wait at least a minute after a secondary rate limit with no headers.
SECONDARY_LIMIT_DEFAULT_WAIT = 60.0
MAX_CACHE_ENTRIES = 256

Params = Mapping[str, str | int]


class GitHubError(Exception):
    """Base class. `str(error)` is a short message that is safe to show to the model."""

    kind = "github_error"

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class GitHubAuthError(GitHubError):
    kind = "unauthorized"


class GitHubPermissionError(GitHubError):
    kind = "forbidden"


class GitHubNotFoundError(GitHubError):
    kind = "not_found"


class GitHubValidationError(GitHubError):
    kind = "validation_failed"


class GitHubRateLimitError(GitHubError):
    kind = "rate_limited"

    def __init__(self, message: str, retry_after_seconds: float, status: int | None = None):
        super().__init__(message, status)
        self.retry_after_seconds = retry_after_seconds


class GitHubServerError(GitHubError):
    kind = "server_error"


class GitHubNetworkError(GitHubError):
    kind = "network_error"


class GitHubTimeoutError(GitHubNetworkError):
    kind = "timeout"


@dataclass(frozen=True)
class GitHubResponse:
    data: Any
    status: int
    has_next: bool


def _short(text: str, limit: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _github_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    if isinstance(body, dict) and isinstance(body.get("message"), str):
        return _short(body["message"])
    return ""


class GitHubClient:
    """Read-only GitHub client. Use `async with GitHubClient(...) as gh:`."""

    def __init__(
        self,
        token: str | None,
        *,
        base_url: str = GITHUB_API_URL,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        max_retries: int = MAX_RETRIES,
        max_rate_limit_wait: float = MAX_RATE_LIMIT_WAIT_SECONDS,
        cache_ttl_seconds: float = 0.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.time,
    ):
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "User-Agent": f"repopilot/{__version__}",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout),
            transport=transport,
            # httpx drops the Authorization header if a redirect leaves the origin.
            follow_redirects=True,
        )
        self._max_retries = max_retries
        self._max_rate_limit_wait = max_rate_limit_wait
        self._cache_ttl = cache_ttl_seconds
        self._cache: dict[
            tuple[str, tuple[tuple[str, str], ...]], tuple[float, GitHubResponse]
        ] = {}
        self._sleep = sleep
        self._clock = clock
        self.has_token = bool(token)

    async def __aenter__(self) -> GitHubClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    def __repr__(self) -> str:
        return f"GitHubClient(has_token={self.has_token})"

    # --- public API: GET only -------------------------------------------------------------

    async def get(self, path: str, params: Params | None = None) -> GitHubResponse:
        """GET a path under the API base URL, with retries and error mapping."""
        if not path.startswith("/") or "://" in path or ".." in path or "?" in path:
            raise ValueError("path must be a relative API path such as /repos/o/r")
        clean_params = {k: str(v) for k, v in (params or {}).items()}
        cache_key = (path, tuple(sorted(clean_params.items())))

        if self._cache_ttl > 0:
            hit = self._cache.get(cache_key)
            if hit and hit[0] > self._clock():
                return hit[1]

        result = await self._get_with_retries(path, clean_params)

        if self._cache_ttl > 0:
            if len(self._cache) >= MAX_CACHE_ENTRIES:
                self._cache.clear()
            self._cache[cache_key] = (self._clock() + self._cache_ttl, result)
        return result

    # --- internals --------------------------------------------------------------------------

    async def _get_with_retries(self, path: str, params: dict[str, str]) -> GitHubResponse:
        attempt = 0
        while True:
            try:
                response = await self._http.get(path, params=params)
            except httpx.TimeoutException:
                logger.warning("GitHub timeout path=%s attempt=%d", path, attempt + 1)
                if attempt < self._max_retries:
                    await self._sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
                    attempt += 1
                    continue
                raise GitHubTimeoutError(
                    "GitHub did not answer in time after several tries. Try again later."
                ) from None
            except httpx.TransportError as exc:
                logger.warning(
                    "GitHub network error path=%s attempt=%d type=%s",
                    path,
                    attempt + 1,
                    type(exc).__name__,
                )
                if attempt < self._max_retries:
                    await self._sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
                    attempt += 1
                    continue
                raise GitHubNetworkError(
                    "Could not reach GitHub (network error) after several tries."
                ) from None

            status = response.status_code
            logger.debug("GitHub GET path=%s status=%d attempt=%d", path, status, attempt + 1)

            if 200 <= status < 300:
                try:
                    data = response.json() if response.content else None
                except ValueError:
                    raise GitHubServerError(
                        "GitHub returned a response that is not JSON."
                    ) from None
                return GitHubResponse(data=data, status=status, has_next="next" in response.links)

            wait = self._rate_limit_wait(response)
            if wait is not None:
                if wait <= self._max_rate_limit_wait and attempt < self._max_retries:
                    logger.info("GitHub rate limit, waiting %.1fs before retry", wait)
                    await self._sleep(wait)
                    attempt += 1
                    continue
                seconds = max(1, round(wait))
                raise GitHubRateLimitError(
                    f"GitHub rate limit reached. Try again in about {seconds} seconds.",
                    retry_after_seconds=seconds,
                    status=status,
                )

            if status >= 500:
                if attempt < self._max_retries:
                    await self._sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])
                    attempt += 1
                    continue
                raise GitHubServerError(
                    f"GitHub had a server error ({status}) after several tries. Try again later.",
                    status,
                )

            raise self._client_error(response)

    def _rate_limit_wait(self, response: httpx.Response) -> float | None:
        """Return seconds to wait if this response is a rate limit, otherwise None.

        A 403 is only a rate limit when GitHub says so (headers or message); otherwise it is a
        permission problem. This is how rate limits are told apart from permission errors.
        """
        status = response.status_code
        if status not in (403, 429):
            return None
        headers = response.headers
        retry_after = headers.get("retry-after")
        remaining = headers.get("x-ratelimit-remaining")
        reset = headers.get("x-ratelimit-reset")
        message = _github_message(response).lower()

        if retry_after is not None:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                return SECONDARY_LIMIT_DEFAULT_WAIT
        if remaining == "0" and reset is not None:
            try:
                return max(0.0, float(reset) - self._clock())
            except ValueError:
                return SECONDARY_LIMIT_DEFAULT_WAIT
        if status == 429 or "rate limit" in message:
            return SECONDARY_LIMIT_DEFAULT_WAIT
        return None

    def _client_error(self, response: httpx.Response) -> GitHubError:
        status = response.status_code
        detail = _github_message(response)
        if status == 401:
            return GitHubAuthError(
                "GitHub rejected the token (401). Check that GITHUB_TOKEN is set, valid and not "
                "expired.",
                status,
            )
        if status == 403:
            return GitHubPermissionError(
                "GitHub denied access (403). The token lacks the read permission this needs; "
                "see docs/TOKEN_SETUP.md.",
                status,
            )
        if status == 404:
            return GitHubNotFoundError(
                "Not found on GitHub (404). The repository may not exist, or the token cannot "
                "see it.",
                status,
            )
        if status == 422:
            suffix = f" GitHub said: {detail}" if detail else ""
            return GitHubValidationError(
                f"GitHub could not process the request (422).{suffix}", status
            )
        return GitHubError(f"GitHub returned an unexpected status {status}.", status)
