"""Issue tools: list_issues (one repository) and search_issues (across allowed repositories)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from repopilot.config import DEFAULT_PER_PAGE, MAX_QUERY_LENGTH
from repopilot.github_client import GitHubError, GitHubNotFoundError, GitHubValidationError
from repopilot.models import FailedRepository, Issue, IssueListResult, SearchIssuesResult
from repopilot.policy import (
    BODY_PREVIEW_CHARS,
    SEARCH_RESULT_CAP,
    TITLE_MAX_CHARS,
    PolicyViolation,
    repo_from_api_url,
    sanitize_untrusted,
    validate_labels,
    validate_pagination,
    validate_query,
    validate_search_pagination,
)
from repopilot.runtime import READ_ONLY, Runtime
from repopilot.tools.repositories import Owner, Page, PerPage, Repo, fetch_repository

State = Annotated[Literal["open", "closed", "all"], Field(description="Issue state filter.")]
Labels = Annotated[
    list[str] | None,
    Field(description="Only issues that have ALL of these labels, e.g. ['bug']. Max 10."),
]

LIST_ISSUES_DESCRIPTION = """List issues in ONE allowed repository, newest first, optionally \
filtered by state and labels. Pull requests are removed from the results.

Use when: the user wants the issues of a specific repository, e.g. "show open bugs in acme/api", \
"list closed issues in acme/webapp", "what issues are labelled docs?".
Do not use when: the user is searching by words or across several repositories (use \
search_issues), wants pull requests (use list_pull_requests), or asks which issues are inactive \
or stale (use detect_stale_issues). Read-only; it cannot create, close, label or comment."""

SEARCH_ISSUES_DESCRIPTION = """Full-text search for issues across ALL allowed repositories \
(GitHub search syntax for words, e.g. 'login timeout'). RepoPilot adds the allowed repositories \
itself; do not put repo:, org: or user: in the query. Pull requests are excluded.

Use when: the user looks for issues by topic or keyword, or across more than one repository, e.g. \
"find issues about login", "any bug reports mentioning timeout in any repo?".
Do not use when: the user just wants to list one repository's issues without a keyword (use \
list_issues), wants pull requests (use list_pull_requests), or wants stale issues (use \
detect_stale_issues). Read-only."""


def to_issue(full_name: str, data: dict[str, Any]) -> tuple[Issue, bool]:
    title, title_cut = sanitize_untrusted(data.get("title") or "", TITLE_MAX_CHARS)
    # Bodies are always cut to a short preview by design (never log or return full bodies),
    # so only a shortened title counts as truncation.
    preview, _ = sanitize_untrusted(data.get("body"), BODY_PREVIEW_CHARS)
    labels = [
        sanitize_untrusted(lb.get("name"), 50)[0] or ""
        for lb in (data.get("labels") or [])
        if isinstance(lb, dict)
    ]
    issue = Issue(
        repository=full_name,
        number=int(data["number"]),
        title=title or "",
        state=str(data.get("state", "")),
        labels=labels,
        author=(data.get("user") or {}).get("login"),
        comments=int(data.get("comments") or 0),
        created_at=data.get("created_at"),
        updated_at=data.get("updated_at"),
        closed_at=data.get("closed_at"),
        html_url=data.get("html_url"),
        body_preview=preview,
    )
    return issue, title_cut


def is_pull_request(item: dict[str, Any]) -> bool:
    return bool(item.get("pull_request"))


def register(server: MCPServer, rt: Runtime) -> None:
    @server.tool(
        name="list_issues",
        title="List issues in a repository",
        description=LIST_ISSUES_DESCRIPTION,
        annotations=READ_ONLY,
    )
    async def list_issues(
        owner: Owner,
        repo: Repo,
        state: State = "open",
        labels: Labels = None,
        page: Page = 1,
        per_page: PerPage = DEFAULT_PER_PAGE,
    ) -> IssueListResult:
        args = {
            "owner": owner,
            "repo": repo,
            "state": state,
            "labels": labels,
            "page": page,
            "per_page": per_page,
        }

        async def work() -> IssueListResult:
            full_name = await rt.require_repo(owner, repo)
            validate_pagination(page, per_page)
            clean_labels = validate_labels(labels)
            params: dict[str, str | int] = {
                "state": state,
                "page": page,
                "per_page": per_page,
                "sort": "created",
                "direction": "desc",
            }
            if clean_labels:
                params["labels"] = ",".join(clean_labels)
            resp = await rt.github.get(f"/repos/{full_name}/issues", params)
            items = resp.data if isinstance(resp.data, list) else []
            issues, truncated, removed = [], False, 0
            for item in items:
                if is_pull_request(item):
                    removed += 1
                    continue
                issue, cut = to_issue(full_name, item)
                truncated = truncated or cut
                issues.append(issue)
            warnings = []
            if removed:
                warnings.append(
                    f"{removed} pull request(s) on this GitHub page were removed, so this page "
                    "has fewer items than per_page. Use list_pull_requests for PRs."
                )
            if truncated:
                warnings.append("Some titles were shortened.")
            return IssueListResult(
                page=page,
                per_page=per_page,
                has_more=resp.has_next,
                truncated=truncated,
                warnings=warnings,
                repository=full_name,
                issues=issues,
            )

        return await rt.run("list_issues", args, work)

    @server.tool(
        name="search_issues",
        title="Search issues across allowed repositories",
        description=SEARCH_ISSUES_DESCRIPTION,
        annotations=READ_ONLY,
    )
    async def search_issues(
        query: Annotated[
            str,
            Field(
                max_length=MAX_QUERY_LENGTH,
                description="Words to search for, e.g. 'login timeout'. No repo:/org:/user:.",
            ),
        ],
        state: State = "all",
        labels: Labels = None,
        page: Page = 1,
        per_page: PerPage = DEFAULT_PER_PAGE,
    ) -> SearchIssuesResult:
        args = {
            "query": query,
            "state": state,
            "labels": labels,
            "page": page,
            "per_page": per_page,
        }

        async def work() -> SearchIssuesResult:
            rt.policy.require_any()
            text = validate_query(query)
            validate_search_pagination(page, per_page)
            clean_labels = validate_labels(labels)

            failed: list[FailedRepository] = []
            targets: list[str] = []
            for name in rt.policy.allowed:
                try:
                    if rt.guard is not None:
                        await rt.guard.check(name)
                    targets.append(name)
                except (PolicyViolation, GitHubError) as exc:
                    failed.append(FailedRepository(repository=name, error=str(exc)))
            if not targets:
                raise ToolError("No allowed repository could be searched: " + _names(failed))

            def build_query(repos: list[str]) -> str:
                parts = [text, "is:issue"]
                if state != "all":
                    parts.append(f"is:{state}")
                parts += [f'label:"{lb}"' for lb in clean_labels]
                parts += [f"repo:{r}" for r in repos]
                return " ".join(parts)

            params: dict[str, str | int] = {"page": page, "per_page": per_page}
            try:
                resp = await rt.github.get("/search/issues", {"q": build_query(targets), **params})
            except (GitHubValidationError, GitHubNotFoundError):
                # GitHub rejects the whole search if one repo: qualifier is not accessible.
                # Find which repositories fail, report them, and search the rest.
                still_ok = []
                for name in targets:
                    try:
                        await fetch_repository(rt, name)
                        still_ok.append(name)
                    except (GitHubError, PolicyViolation) as exc:
                        failed.append(FailedRepository(repository=name, error=str(exc)))
                if not still_ok or still_ok == targets:
                    raise
                targets = still_ok
                resp = await rt.github.get("/search/issues", {"q": build_query(targets), **params})

            body = resp.data if isinstance(resp.data, dict) else {}
            target_set = set(targets)
            issues, dropped, truncated = [], 0, False
            for item in body.get("items") or []:
                full_name = repo_from_api_url(item.get("repository_url"))
                # Defence in depth: never return a result from outside the allowlist.
                if full_name is None or full_name not in target_set or is_pull_request(item):
                    dropped += 1
                    continue
                issue, cut = to_issue(full_name, item)
                truncated = truncated or cut
                issues.append(issue)

            total = int(body.get("total_count") or 0)
            warnings = [f"Could not search {f.repository}: {f.error}" for f in failed]
            if dropped:
                warnings.append(
                    f"{dropped} result(s) outside the allowed repositories (or PRs) were removed."
                )
            if body.get("incomplete_results"):
                warnings.append("GitHub reported incomplete search results (search timed out).")
                truncated = True
            if total > SEARCH_RESULT_CAP:
                warnings.append(
                    f"{total} matches, but GitHub search only returns the first "
                    f"{SEARCH_RESULT_CAP}. Narrow the query."
                )
            return SearchIssuesResult(
                page=page,
                per_page=per_page,
                has_more=page * per_page < min(total, SEARCH_RESULT_CAP),
                truncated=truncated or bool(failed) or bool(dropped),
                warnings=warnings,
                searched_repositories=sorted(targets),
                total_count=total,
                issues=issues,
                failed_repositories=failed,
            )

        return await rt.run("search_issues", args, work)


def _names(failed: list[FailedRepository]) -> str:
    return "; ".join(f"{f.repository} ({f.error})" for f in failed)
