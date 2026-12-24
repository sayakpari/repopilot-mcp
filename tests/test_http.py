"""Stage 8: public-demo HTTP mode, via a real uvicorn server and the SDK's HTTP client."""

from __future__ import annotations

import asyncio
import json
import socket
from contextlib import asynccontextmanager

import httpx
import pytest
import uvicorn
from mcp.client import Client

from repopilot.audit import AuditLog
from repopilot.config import ConfigError, load_settings
from repopilot.github_client import GitHubClient
from repopilot.http_app import SlidingWindowLimiter
from repopilot.server import StartupError, prepare_http, uvicorn_config

from conftest import FIXED_NOW, error_text

DEMO_ENV = {
    "REPOPILOT_TRANSPORT": "http",
    "REPOPILOT_PUBLIC_DEMO": "true",
    "REPOPILOT_ALLOWED_REPOS": "acme/webapp,acme/api,acme/secret-internal",
    "REPOPILOT_HOST": "127.0.0.1",
    "REPOPILOT_ALLOWED_HOSTS": "repopilot-demo.onrender.com",
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


async def _no_sleep(_s):
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _with_ip(ip: str) -> dict[str, str]:
    return {**MCP_HEADERS, "CF-Connecting-IP": ip}


@asynccontextmanager
async def demo_server(fake, env=None, audit=None):
    settings = load_settings({**DEMO_ENV, **(env or {})})
    github = GitHubClient(
        "demo-token", transport=fake.transport(), sleep=_no_sleep, cache_ttl_seconds=60
    )
    app, rt = await prepare_http(settings, github=github, audit=audit)
    rt.clock = lambda: FIXED_NOW
    port = _free_port()
    server = uvicorn.Server(uvicorn_config(app, settings, port=port))
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn exposes a flag, not an event
        await asyncio.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}", rt
    finally:
        server.should_exit = True
        await task
        await github.aclose()


# --- startup -----------------


async def test_http_without_public_demo_refuses_to_start(fake):
    settings = load_settings({**DEMO_ENV, "REPOPILOT_PUBLIC_DEMO": "false"})
    with pytest.raises(ConfigError, match="REPOPILOT_PUBLIC_DEMO=true"):
        await prepare_http(settings, github=GitHubClient("t", transport=fake.transport()))


async def test_refuses_token_that_can_see_private_repos(fake):
    fake.token_sees_private = True
    settings = load_settings(DEMO_ENV)
    with pytest.raises(StartupError, match="private repositories"):
        await prepare_http(settings, github=GitHubClient("t", transport=fake.transport()))


async def test_refuses_when_no_allowed_repo_is_public(fake):
    settings = load_settings({**DEMO_ENV, "REPOPILOT_ALLOWED_REPOS": "acme/secret-internal"})
    with pytest.raises(StartupError, match="none of the allowed"):
        await prepare_http(settings, github=GitHubClient("t", transport=fake.transport()))


# --- live HTTP behaviour -----------------


async def test_health_reveals_no_configuration(fake):
    async with demo_server(fake) as (url, _), httpx.AsyncClient() as http:
        resp = await http.get(f"{url}/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    for secret in ("acme", "demo-token", "repopilot", "0.1.0"):
        assert secret not in resp.text.lower()
    assert "server" not in {k.lower() for k in resp.headers}


async def test_tool_listing_and_successful_call_over_http(fake):
    async with demo_server(fake) as (url, _), Client(f"{url}/mcp") as client:
        tools = (await client.list_tools()).tools
        ok = await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
    assert len(tools) == 8
    assert ok.is_error is False
    assert ok.structured_content["repository"]["full_name"] == "acme/webapp"


async def test_private_repo_is_blocked_even_if_allowlisted(fake):
    async with demo_server(fake) as (url, _), Client(f"{url}/mcp") as client:
        private = await client.call_tool(
            "list_issues", {"owner": "acme", "repo": "secret-internal"}
        )
        outside = await client.call_tool(
            "get_repository", {"owner": "other", "repo": "not-allowed"}
        )
        listing = await client.call_tool("list_repositories", {})
        search = await client.call_tool("search_issues", {"query": "salary"})
    assert private.is_error is True
    assert "not a public repository" in error_text(private)
    assert outside.is_error is True
    names = [r["full_name"] for r in listing.structured_content["repositories"]]
    assert "acme/secret-internal" not in names
    failed = listing.structured_content["failed_repositories"]
    assert failed[0]["repository"] == "acme/secret-internal"
    assert "acme/secret-internal" not in search.structured_content["searched_repositories"]
    assert search.structured_content["issues"] == []


async def test_repo_made_private_after_startup_is_blocked(fake):
    async with demo_server(fake) as (url, rt):
        rt.github._cache.clear()
        fake.repos["acme/api"]["private"] = True
        fake.repos["acme/api"]["visibility"] = "private"
        async with Client(f"{url}/mcp") as client:
            result = await client.call_tool("list_issues", {"owner": "acme", "repo": "api"})
    assert result.is_error is True
    assert "not a public repository" in error_text(result)


async def test_per_client_request_limit_returns_429(fake):
    env = {"REPOPILOT_RATE_LIMIT_PER_MINUTE": "3"}
    async with demo_server(fake, env=env) as (url, _), httpx.AsyncClient() as http:
        codes = []
        for _ in range(5):
            resp = await http.post(f"{url}/mcp", headers=MCP_HEADERS, json=LIST_TOOLS)
            codes.append(resp.status_code)
        health = await http.get(f"{url}/health")
    assert 429 not in codes[:3]
    assert codes[3:] == [429, 429]
    assert int(resp.headers["Retry-After"]) >= 1
    assert resp.json()["error"] == "rate_limited"
    assert health.status_code == 200  # health is not rate limited


async def test_rate_limit_uses_configured_client_header(fake):
    env = {"REPOPILOT_RATE_LIMIT_PER_MINUTE": "2", "REPOPILOT_CLIENT_IP_HEADER": "cf-connecting-ip"}
    async with demo_server(fake, env=env) as (url, _), httpx.AsyncClient() as http:
        a = []
        for _ in range(3):
            r = await http.post(f"{url}/mcp", headers=_with_ip("1.1.1.1"), json=LIST_TOOLS)
            a.append(r.status_code)
        b = await http.post(f"{url}/mcp", headers=_with_ip("2.2.2.2"), json=LIST_TOOLS)
    assert a[2] == 429
    assert b.status_code != 429


async def test_global_limit_caps_spoofed_addresses(fake):
    env = {
        "REPOPILOT_RATE_LIMIT_PER_MINUTE": "100",
        "REPOPILOT_GLOBAL_RATE_LIMIT_PER_MINUTE": "3",
        "REPOPILOT_CLIENT_IP_HEADER": "cf-connecting-ip",
    }
    async with demo_server(fake, env=env) as (url, _), httpx.AsyncClient() as http:
        codes = []
        for i in range(5):
            r = await http.post(f"{url}/mcp", headers=_with_ip(f"9.9.9.{i}"), json=LIST_TOOLS)
            codes.append(r.status_code)
    assert codes[3:] == [429, 429]


async def test_request_size_limit(fake):
    async with demo_server(fake) as (url, _), httpx.AsyncClient() as http:
        big = {**LIST_TOOLS, "params": {"pad": "x" * (70 * 1024)}}
        resp = await http.post(f"{url}/mcp", headers=MCP_HEADERS, content=json.dumps(big))
    assert resp.status_code == 413


async def test_host_and_origin_checks(fake):
    async with demo_server(fake) as (url, _), httpx.AsyncClient() as http:
        bad_host = await http.post(
            f"{url}/mcp", headers={**MCP_HEADERS, "Host": "evil.example"}, json=LIST_TOOLS
        )
        good_host = await http.post(
            f"{url}/mcp",
            headers={**MCP_HEADERS, "Host": "repopilot-demo.onrender.com"},
            json=LIST_TOOLS,
        )
        bad_origin = await http.post(
            f"{url}/mcp",
            headers={**MCP_HEADERS, "Origin": "https://evil.example"},
            json=LIST_TOOLS,
        )
    assert bad_host.status_code == 421
    assert good_host.status_code not in (421, 403)
    assert bad_origin.status_code == 403


async def test_http_calls_are_audited_with_hashed_client(fake, tmp_path):
    audit = AuditLog(str(tmp_path / "audit.db"))
    async with demo_server(fake, audit=audit) as (url, _), Client(f"{url}/mcp") as client:
        await client.call_tool("get_repository", {"owner": "acme", "repo": "api"})
    rows = audit.recent()
    audit.close()
    assert rows[0]["tool"] == "get_repository"
    assert rows[0]["client"] and rows[0]["client"] != "127.0.0.1"
    assert len(rows[0]["client"]) == 12


async def test_cache_reduces_github_calls(fake):
    async with demo_server(fake) as (url, _), Client(f"{url}/mcp") as client:
        await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
        before = len(fake.requests)
        for _ in range(3):
            await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
    assert len(fake.requests) == before


def test_sliding_window_limiter():
    now = [0.0]
    lim = SlidingWindowLimiter(2, window=60, clock=lambda: now[0])
    assert lim.hit("a") == 0
    assert lim.hit("a") == 0
    assert lim.hit("a") == pytest.approx(60)
    assert lim.hit("b") == 0
    now[0] = 60.0
    assert lim.hit("a") == 0
