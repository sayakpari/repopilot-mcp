"""End-to-end: start `python -m repopilot` as a real subprocess and talk MCP over stdio.

GitHub is replaced by a local fake HTTP server (REPOPILOT_GITHUB_API_URL), so no network or
token is needed. If the server printed anything except protocol messages to stdout, the client
would fail to parse it, so this also checks that logs go to stderr.
"""

from __future__ import annotations

import os
import sys

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from fake_github import FakeGitHubServer


def _params(fake_url: str, tmp_path) -> StdioServerParameters:
    env = {
        k: v for k, v in os.environ.items() if k in {"SYSTEMROOT", "PATH", "TEMP", "TMP", "HOME"}
    }
    env.update(
        {
            "REPOPILOT_ALLOWED_REPOS": "acme/webapp,acme/api",
            "REPOPILOT_GITHUB_API_URL": fake_url,
            "GITHUB_TOKEN": "fake-token-for-e2e",
            "DATABASE_PATH": str(tmp_path / "audit.db"),
            "LOG_LEVEL": "DEBUG",  # maximum logging, still must not touch stdout
        }
    )
    return StdioServerParameters(
        command=sys.executable, args=["-m", "repopilot"], env=env, cwd=str(tmp_path)
    )


async def test_stdio_get_repository_end_to_end(tmp_path):
    with FakeGitHubServer() as gh:
        async with Client(_params(gh.url, tmp_path)) as client:
            tools = (await client.list_tools()).tools
            assert "get_repository" in {t.name for t in tools}

            ok = await client.call_tool("get_repository", {"owner": "acme", "repo": "api"})
            assert ok.is_error is False
            assert ok.structured_content["repository"]["language"] == "Python"

            blocked = await client.call_tool(
                "get_repository", {"owner": "other", "repo": "not-allowed"}
            )
            assert blocked.is_error is True
        assert ("GET", "/repos/acme/api", {}) in gh.fake.requests
        assert all(path != "/repos/other/not-allowed" for _, path, _ in gh.fake.requests)
