"""Repository tools: list_repositories, get_repository."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from repopilot.config import DEFAULT_PER_PAGE, MAX_PER_PAGE
from repopilot.github_client import GitHubError
from repopilot.models import FailedRepository, Repository, RepositoryListResult, RepositoryResult
from repopilot.policy import PolicyViolation, sanitize_untrusted, validate_pagination
from repopilot.runtime import READ_ONLY, Runtime

Owner = Annotated[
    str, Field(description="Repository owner (user or organisation), e.g. 'octocat'.")
]
Repo = Annotated[str, Field(description="Repository name without the owner, e.g. 'hello-world'.")]
Page = Annotated[int, Field(ge=1, description="Page number, starting at 1.")]
PerPage = Annotated[
    int, Field(ge=1, le=MAX_PER_PAGE, description=f"Items per page (1-{MAX_PER_PAGE}).")
]

GET_REPOSITORY_DESCRIPTION = """Get selected metadata for ONE allowed GitHub repository: \
description, visibility, default branch, language, stars, forks, open issue+PR count, topics, \
license and created/updated/pushed dates.

Use when: the user asks about a specific repository's details, e.g. "what language is acme/api \
written in?", "when was acme/webapp last pushed?", "is it archived?".
Do not use when: you need to know which repositories exist (use list_repositories), you need the \
actual issues or pull requests (use list_issues / list_pull_requests), or you want activity or \
health numbers (use get_repository_health). Read-only; it cannot change anything."""

LIST_REPOSITORIES_DESCRIPTION = """List the repositories RepoPilot is allowed to read, with basic \
metadata for each. Only repositories in the server's allowlist are ever returned.

Use when: the user asks which repositories are available, wants an overview or comparison of all \
of them, or you need valid owner/repo names before calling another tool.
Do not use when: the user already named one repository and wants its details (use \
get_repository), or wants issues or pull requests (use the issue/PR tools). Read-only."""


def to_repository(data: dict[str, Any]) -> tuple[Repository, bool]:
    description, truncated = sanitize_untrusted(data.get("description"), 500)
    license_info = data.get("license") or {}
    repo = Repository(
        full_name=str(data.get("full_name", "")).lower(),
        description=description,
        visibility=data.get("visibility") or ("private" if data.get("private") else "public"),
        private=bool(data.get("private")),
        archived=bool(data.get("archived")),
        default_branch=data.get("default_branch"),
        language=data.get("language"),
        stars=int(data.get("stargazers_count") or 0),
        forks=int(data.get("forks_count") or 0),
        open_issues_and_pull_requests=int(data.get("open_issues_count") or 0),
        topics=[str(t) for t in (data.get("topics") or [])][:20],
        license=license_info.get("spdx_id") if isinstance(license_info, dict) else None,
        created_at=data.get("created_at"),
        updated_at=data.get("updated_at"),
        pushed_at=data.get("pushed_at"),
        html_url=data.get("html_url"),
    )
    return repo, truncated


async def fetch_repository(rt: Runtime, full_name: str) -> tuple[Repository, bool]:
    """GET one repository and make sure GitHub answered for the repository we asked about.

    If a repository was renamed, GitHub redirects to the new name. The new name must also be on
    the allowlist, otherwise the data is not returned.
    """
    resp = await rt.github.get(f"/repos/{full_name}")
    if not isinstance(resp.data, dict):
        raise PolicyViolation("GitHub returned an unexpected repository response.")
    repo, truncated = to_repository(resp.data)
    if repo.full_name != full_name and not rt.policy.is_allowed(repo.full_name):
        raise PolicyViolation(
            f"'{full_name}' now points to '{repo.full_name}', which is not in the allowlist."
        )
    return repo, truncated


def register(server: MCPServer, rt: Runtime) -> None:
    @server.tool(
        name="get_repository",
        title="Get repository",
        description=GET_REPOSITORY_DESCRIPTION,
        annotations=READ_ONLY,
    )
    async def get_repository(owner: Owner, repo: Repo) -> RepositoryResult:
        async def work() -> RepositoryResult:
            full_name = await rt.require_repo(owner, repo)
            repository, truncated = await fetch_repository(rt, full_name)
            warnings = ["Description was shortened."] if truncated else []
            return RepositoryResult(
                per_page=1, repository=repository, truncated=truncated, warnings=warnings
            )

        return await rt.run("get_repository", {"owner": owner, "repo": repo}, work)

    @server.tool(
        name="list_repositories",
        title="List allowed repositories",
        description=LIST_REPOSITORIES_DESCRIPTION,
        annotations=READ_ONLY,
    )
    async def list_repositories(
        page: Page = 1, per_page: PerPage = DEFAULT_PER_PAGE
    ) -> RepositoryListResult:
        async def work() -> RepositoryListResult:
            rt.policy.require_any()
            validate_pagination(page, per_page)
            allowed = rt.policy.allowed
            start = (page - 1) * per_page
            selected = allowed[start : start + per_page]

            async def one(full_name: str) -> Repository | FailedRepository:
                try:
                    if rt.guard is not None:
                        await rt.guard.check(full_name)
                    repository, _ = await fetch_repository(rt, full_name)
                    return repository
                except (GitHubError, PolicyViolation) as exc:
                    return FailedRepository(repository=full_name, error=str(exc))

            results = await asyncio.gather(*(one(name) for name in selected))
            repositories = [r for r in results if isinstance(r, Repository)]
            failed = [r for r in results if isinstance(r, FailedRepository)]
            if failed and not repositories:
                # Nothing succeeded: that is a failure, not an empty success.
                raise ToolError(
                    "Could not read any allowed repository: "
                    + "; ".join(f"{f.repository} ({f.error})" for f in failed)
                )
            warnings = [f"Could not read {f.repository}: {f.error}" for f in failed]
            if not selected and allowed:
                warnings.append(f"Page {page} is past the end; there are {len(allowed)} repos.")
            return RepositoryListResult(
                page=page,
                per_page=per_page,
                has_more=start + per_page < len(allowed),
                truncated=bool(failed),
                warnings=warnings,
                total_allowed=len(allowed),
                repositories=repositories,
                failed_repositories=failed,
            )

        return await rt.run("list_repositories", {"page": page, "per_page": per_page}, work)
