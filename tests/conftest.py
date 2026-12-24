from __future__ import annotations

import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import pytest
from mcp.client import Client

sys.path.insert(0, str(Path(__file__).parent))

from repopilot.config import load_settings
from repopilot.github_client import GitHubClient
from repopilot.server import build_server

from fake_github import NOW, FakeGitHub

FIXED_NOW = datetime.fromisoformat(NOW)
DEFAULT_REPOS = "acme/webapp,acme/api,acme/archive-old"


async def _no_sleep(_seconds: float) -> None:
    return None


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def make_client(fake: FakeGitHub) -> Callable:
    """Return an async context manager: `async with make_client(repos=...) as (client, rt):`."""

    @asynccontextmanager
    async def _make(
        repos: str = DEFAULT_REPOS, env: dict[str, str] | None = None, **build_kwargs
    ) -> AsyncIterator:
        settings = load_settings({"REPOPILOT_ALLOWED_REPOS": repos, **(env or {})})
        github = GitHubClient(
            "test-token",
            transport=fake.transport(),
            sleep=_no_sleep,
            cache_ttl_seconds=settings.cache_ttl_seconds,
        )
        server, rt = build_server(settings, github=github, clock=lambda: FIXED_NOW, **build_kwargs)
        async with Client(server) as client:
            yield client, rt
        await github.aclose()

    return _make


def error_text(result) -> str:
    return " ".join(getattr(block, "text", "") for block in result.content)
