"""Pull request tool: list_pull_requests."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from pydantic import Field

from repopilot.config import DEFAULT_PER_PAGE
from repopilot.models import PullRequest, PullRequestListResult
from repopilot.policy import TITLE_MAX_CHARS, sanitize_untrusted, validate_pagination
from repopilot.runtime import READ_ONLY, Runtime
from repopilot.tools.repositories import Owner, Page, PerPage, Repo

PRState = Annotated[Literal["open", "closed", "all"], Field(description="PR state filter.")]

LIST_PULL_REQUESTS_DESCRIPTION = """List pull requests in ONE allowed repository, newest first, \
with draft status, merged status and requested reviewers/teams.

Use when: the user asks to see pull requests of a specific repository, e.g. "show open PRs in \
acme/webapp", "which PRs were merged recently in acme/api?", "who is requested to review #13?".
Do not use when: the user asks which PRs are stuck waiting for review (use \
analyze_review_bottlenecks), wants issues (use list_issues or search_issues), or wants merge \
counts over time (use get_repository_health). Read-only; it cannot merge, approve or comment."""


def to_pull_request(full_name: str, data: dict[str, Any]) -> tuple[PullRequest, bool]:
    title, cut = sanitize_untrusted(data.get("title") or "", TITLE_MAX_CHARS)
    pr = PullRequest(
        repository=full_name,
        number=int(data["number"]),
        title=title or "",
        state=str(data.get("state", "")),
        draft=bool(data.get("draft")),
        merged=bool(data.get("merged_at")),
        author=(data.get("user") or {}).get("login"),
        labels=[lb.get("name", "") for lb in (data.get("labels") or []) if isinstance(lb, dict)],
        requested_reviewers=[
            u.get("login", "") for u in (data.get("requested_reviewers") or []) if u
        ],
        requested_teams=[t.get("slug", "") for t in (data.get("requested_teams") or []) if t],
        created_at=data.get("created_at"),
        updated_at=data.get("updated_at"),
        closed_at=data.get("closed_at"),
        merged_at=data.get("merged_at"),
        html_url=data.get("html_url"),
    )
    return pr, cut


def register(server: MCPServer, rt: Runtime) -> None:
    @server.tool(
        name="list_pull_requests",
        title="List pull requests in a repository",
        description=LIST_PULL_REQUESTS_DESCRIPTION,
        annotations=READ_ONLY,
    )
    async def list_pull_requests(
        owner: Owner,
        repo: Repo,
        state: PRState = "open",
        page: Page = 1,
        per_page: PerPage = DEFAULT_PER_PAGE,
    ) -> PullRequestListResult:
        args = {"owner": owner, "repo": repo, "state": state, "page": page, "per_page": per_page}

        async def work() -> PullRequestListResult:
            full_name = await rt.require_repo(owner, repo)
            validate_pagination(page, per_page)
            resp = await rt.github.get(
                f"/repos/{full_name}/pulls",
                {
                    "state": state,
                    "page": page,
                    "per_page": per_page,
                    "sort": "created",
                    "direction": "desc",
                },
            )
            prs, truncated = [], False
            for item in resp.data if isinstance(resp.data, list) else []:
                pr, cut = to_pull_request(full_name, item)
                truncated = truncated or cut
                prs.append(pr)
            return PullRequestListResult(
                page=page,
                per_page=per_page,
                has_more=resp.has_next,
                truncated=truncated,
                warnings=["Some titles were shortened."] if truncated else [],
                repository=full_name,
                pull_requests=prs,
            )

        return await rt.run("list_pull_requests", args, work)
