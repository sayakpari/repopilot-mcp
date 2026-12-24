"""Shared state for tools, and the single wrapper every tool call goes through.

`Runtime.run()` is where errors are turned into the SDK's ToolError and where each call is
audited. Tools never catch errors themselves, so no failure can be returned as a success.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol, TypeVar

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from repopilot.config import Settings
from repopilot.github_client import GitHubClient, GitHubError
from repopilot.policy import Policy, PolicyViolation

logger = logging.getLogger(__name__)
T = TypeVar("T")

# Every RepoPilot tool only reads. Clients use these hints to skip confirmation prompts.
READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)


class AuditSink(Protocol):
    def record(
        self,
        *,
        tool: str,
        arguments: dict[str, Any],
        outcome: str,
        error_type: str | None,
        duration_ms: float,
    ) -> None: ...


class RepoGuard(Protocol):
    """Extra per-call check on a repository, used by the public demo (must be public)."""

    async def check(self, full_name: str) -> None: ...


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Runtime:
    settings: Settings
    github: GitHubClient
    policy: Policy
    audit: AuditSink | None = None
    guard: RepoGuard | None = None
    clock: Callable[[], datetime] = field(default=utc_now)

    async def require_repo(self, owner: str, repo: str) -> str:
        """Allowlist check (and public check in demo mode). Runs on every call."""
        full_name = self.policy.require_repo(owner, repo)
        if self.guard is not None:
            await self.guard.check(full_name)
        return full_name

    async def run(
        self, tool: str, arguments: dict[str, Any], work: Callable[[], Awaitable[T]]
    ) -> T:
        started = time.perf_counter()
        outcome, error_type = "ok", None
        try:
            return await work()
        except PolicyViolation as exc:
            outcome, error_type = "blocked", type(exc).__name__
            raise
        except ToolError as exc:
            outcome, error_type = "error", type(exc).__name__
            raise
        except GitHubError as exc:
            outcome, error_type = "error", exc.kind
            raise ToolError(str(exc)) from None
        except Exception as exc:
            # The SDK turns this into a generic "Error executing tool" and logs the traceback.
            outcome, error_type = "crash", type(exc).__name__
            raise
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "tool=%s outcome=%s error=%s ms=%.0f", tool, outcome, error_type, duration_ms
            )
            if self.audit is not None:
                try:
                    self.audit.record(
                        tool=tool,
                        arguments=arguments,
                        outcome=outcome,
                        error_type=error_type,
                        duration_ms=duration_ms,
                    )
                except Exception:  # audit must never break a tool call
                    logger.warning("audit write failed", exc_info=False)
