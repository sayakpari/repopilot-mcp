"""GitHub client tests. All HTTP is mocked with httpx.MockTransport; nothing reaches GitHub."""

from __future__ import annotations

import httpx
import pytest

from repopilot.github_client import (
    BACKOFF_SECONDS,
    GitHubAuthError,
    GitHubClient,
    GitHubError,
    GitHubNetworkError,
    GitHubNotFoundError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubServerError,
    GitHubTimeoutError,
    GitHubValidationError,
)

NOW = 1_800_000_000.0


class Recorder:
    """Plays back a list of responses (or exceptions) and records requests and sleeps."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []
        self.sleeps: list[float] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def client(self, **kwargs) -> GitHubClient:
        return GitHubClient(
            kwargs.pop("token", "test-token"),
            transport=httpx.MockTransport(self.handler),
            sleep=self.sleep,
            clock=lambda: NOW,
            **kwargs,
        )


def ok(data, headers=None) -> httpx.Response:
    return httpx.Response(200, json=data, headers=headers or {})


async def test_get_success_sends_expected_headers():
    rec = Recorder(ok({"full_name": "o/r"}))
    async with rec.client() as gh:
        resp = await gh.get("/repos/o/r")
    assert resp.data == {"full_name": "o/r"}
    assert resp.has_next is False
    req = rec.requests[0]
    assert req.method == "GET"
    assert req.headers["Authorization"] == "Bearer test-token"
    assert req.headers["X-GitHub-Api-Version"]
    assert req.headers["Accept"] == "application/vnd.github+json"
    assert rec.sleeps == []


async def test_no_token_sends_no_authorization_header():
    rec = Recorder(ok({}))
    async with rec.client(token=None) as gh:
        await gh.get("/repos/o/r")
    assert "Authorization" not in rec.requests[0].headers


async def test_client_has_no_write_methods():
    gh = GitHubClient("t")
    for name in ("post", "put", "patch", "delete", "request"):
        assert not hasattr(gh, name), name
    await gh.aclose()


async def test_pagination_link_header_and_params():
    link = '<https://api.github.com/repos/o/r/issues?page=2>; rel="next", <x>; rel="last"'
    rec = Recorder(ok([{"id": 1}], headers={"Link": link}))
    async with rec.client() as gh:
        resp = await gh.get("/repos/o/r/issues", {"page": 1, "per_page": 20})
    assert resp.has_next is True
    assert rec.requests[0].url.params["per_page"] == "20"


@pytest.mark.parametrize("bad", ["repos/o/r", "https://evil.example/x", "/repos/../x", "/a?b=1"])
async def test_rejects_paths_that_could_leave_the_api(bad):
    rec = Recorder(ok({}))
    async with rec.client() as gh:
        with pytest.raises(ValueError):
            await gh.get(bad)
    assert rec.requests == []


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (401, GitHubAuthError),
        (403, GitHubPermissionError),
        (404, GitHubNotFoundError),
        (422, GitHubValidationError),
        (418, GitHubError),
    ],
)
async def test_client_errors_are_mapped_and_not_retried(status, error_type):
    rec = Recorder(httpx.Response(status, json={"message": "nope"}))
    async with rec.client() as gh:
        with pytest.raises(error_type) as info:
            await gh.get("/repos/o/r")
    assert len(rec.requests) == 1
    assert "test-token" not in str(info.value)
    assert not isinstance(info.value, GitHubRateLimitError)


async def test_422_includes_short_github_message():
    rec = Recorder(httpx.Response(422, json={"message": "Validation Failed"}))
    async with rec.client() as gh:
        with pytest.raises(GitHubValidationError, match="Validation Failed"):
            await gh.get("/search/issues")


async def test_5xx_is_retried_three_times_with_increasing_waits_then_fails():
    rec = Recorder(httpx.Response(502))
    async with rec.client() as gh:
        with pytest.raises(GitHubServerError, match="502"):
            await gh.get("/repos/o/r")
    assert len(rec.requests) == 4  # 1 try + 3 retries
    assert rec.sleeps == list(BACKOFF_SECONDS)
    assert rec.sleeps == sorted(rec.sleeps)


async def test_5xx_then_success():
    rec = Recorder(httpx.Response(503), ok({"ok": True}))
    async with rec.client() as gh:
        resp = await gh.get("/repos/o/r")
    assert resp.data == {"ok": True}
    assert len(rec.requests) == 2


async def test_timeout_is_retried_then_raises_timeout_error():
    rec = Recorder(httpx.ReadTimeout("slow"))
    async with rec.client() as gh:
        with pytest.raises(GitHubTimeoutError):
            await gh.get("/repos/o/r")
    assert len(rec.requests) == 4


async def test_network_error_is_retried_then_succeeds():
    rec = Recorder(httpx.ConnectError("down"), httpx.ConnectError("down"), ok({"a": 1}))
    async with rec.client() as gh:
        resp = await gh.get("/repos/o/r")
    assert resp.data == {"a": 1}
    assert rec.sleeps == [BACKOFF_SECONDS[0], BACKOFF_SECONDS[1]]


async def test_network_error_exhausts_retries():
    rec = Recorder(httpx.ConnectError("down"))
    async with rec.client() as gh:
        with pytest.raises(GitHubNetworkError) as info:
            await gh.get("/repos/o/r")
    assert not isinstance(info.value, GitHubTimeoutError)


async def test_default_timeout_is_ten_seconds():
    gh = GitHubClient("t")
    assert gh._http.timeout.read == 10.0
    assert gh._http.timeout.connect == 10.0
    await gh.aclose()


async def test_primary_rate_limit_403_long_wait_is_returned_not_slept():
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW + 600))}
    rec = Recorder(
        httpx.Response(403, json={"message": "API rate limit exceeded"}, headers=headers)
    )
    async with rec.client() as gh:
        with pytest.raises(GitHubRateLimitError) as info:
            await gh.get("/repos/o/r")
    assert info.value.retry_after_seconds == 600
    assert "600 seconds" in str(info.value)
    assert rec.sleeps == []
    assert len(rec.requests) == 1


async def test_rate_limit_is_not_a_permission_error():
    headers = {"retry-after": "120"}
    rec = Recorder(httpx.Response(403, json={"message": "secondary"}, headers=headers))
    async with rec.client() as gh:
        with pytest.raises(GitHubRateLimitError):
            await gh.get("/repos/o/r")


async def test_secondary_rate_limit_message_without_headers_waits_a_minute():
    rec = Recorder(
        httpx.Response(403, json={"message": "You have exceeded a secondary rate limit."})
    )
    async with rec.client() as gh:
        with pytest.raises(GitHubRateLimitError) as info:
            await gh.get("/repos/o/r")
    assert info.value.retry_after_seconds == 60


async def test_short_retry_after_on_429_is_followed_then_succeeds():
    rec = Recorder(httpx.Response(429, headers={"retry-after": "2"}), ok({"ok": 1}))
    async with rec.client() as gh:
        resp = await gh.get("/search/issues")
    assert resp.data == {"ok": 1}
    assert rec.sleeps == [2.0]


async def test_short_reset_is_followed():
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW + 3))}
    rec = Recorder(httpx.Response(403, headers=headers), ok({"ok": 1}))
    async with rec.client() as gh:
        await gh.get("/repos/o/r")
    assert rec.sleeps == [3.0]


async def test_short_rate_limit_still_bounded_by_retry_budget():
    rec = Recorder(httpx.Response(429, headers={"retry-after": "1"}))
    async with rec.client() as gh:
        with pytest.raises(GitHubRateLimitError):
            await gh.get("/repos/o/r")
    assert len(rec.requests) == 4


async def test_5xx_retry_waits_increase():
    rec = Recorder(httpx.Response(500), httpx.Response(500), httpx.Response(500), ok({}))
    async with rec.client() as gh:
        await gh.get("/repos/o/r")
    assert rec.sleeps[0] < rec.sleeps[1] < rec.sleeps[2]


async def test_non_json_success_is_an_error():
    rec = Recorder(httpx.Response(200, content=b"<html>"))
    async with rec.client() as gh:
        with pytest.raises(GitHubServerError, match="not JSON"):
            await gh.get("/repos/o/r")


async def test_cache_reuses_response_within_ttl():
    rec = Recorder(ok({"n": 1}))
    async with rec.client(cache_ttl_seconds=30) as gh:
        a = await gh.get("/repos/o/r")
        b = await gh.get("/repos/o/r")
        await gh.get("/repos/o/r", {"page": 2})
    assert a is b
    assert len(rec.requests) == 2


async def test_cache_off_by_default():
    rec = Recorder(ok({"n": 1}))
    async with rec.client() as gh:
        await gh.get("/repos/o/r")
        await gh.get("/repos/o/r")
    assert len(rec.requests) == 2


async def test_errors_are_not_cached():
    rec = Recorder(httpx.Response(404), ok({"n": 1}))
    async with rec.client(cache_ttl_seconds=30) as gh:
        with pytest.raises(GitHubNotFoundError):
            await gh.get("/repos/o/r")
        assert (await gh.get("/repos/o/r")).data == {"n": 1}


async def test_repr_and_logs_do_not_contain_token(caplog):
    caplog.set_level("DEBUG")
    rec = Recorder(httpx.Response(500), ok({}))
    async with rec.client(token="ghp_SECRETSECRET") as gh:
        await gh.get("/repos/o/r")
        assert "ghp_SECRETSECRET" not in repr(gh)
    assert "ghp_SECRETSECRET" not in caplog.text
    assert "Authorization" not in caplog.text
