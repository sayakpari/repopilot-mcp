"""Analysis tools: detect_stale_issues, analyze_review_bottlenecks, get_repository_health.

Every result states its rule and the exact cutoff timestamp, so the user can check the answer.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from repopilot.github_client import GitHubError, GitHubRateLimitError
from repopilot.models import (
    BottleneckPullRequest,
    HealthMetric,
    RepositoryHealthResult,
    ReviewBottlenecksResult,
    StaleIssue,
    StaleIssuesResult,
)
from repopilot.policy import TITLE_MAX_CHARS, sanitize_untrusted
from repopilot.runtime import READ_ONLY, Runtime
from repopilot.tools.issues import is_pull_request
from repopilot.tools.repositories import Owner, Repo, fetch_repository

STALE_PAGE_SIZE = 50
STALE_MAX_PAGES = 3  # scan at most 150 open items (issues + PRs) per call
STALE_MAX_RESULTS = 50
MAX_REVIEW_PRS = 20  # the spec: check at most 20 PRs per call
HEALTH_SAMPLE_SIZE = 50

Days = Annotated[int, Field(ge=1, le=365)]

STALE_DESCRIPTION = """Find open issues in ONE allowed repository that have had no activity for \
more than `inactive_days` days (default 30). Returns each issue's updated_at timestamp, days \
inactive, the exact rule and the cutoff used.

Use when: the user asks about stale, inactive, abandoned, forgotten or neglected issues, or \
"which issues haven't been touched in N days/months?".
Do not use when: the user wants all issues (use list_issues), keyword search (use \
search_issues), or pull requests waiting for review (use analyze_review_bottlenecks). \
Read-only; it never closes or labels issues."""

REVIEW_DESCRIPTION = """Find open, non-draft pull requests in ONE allowed repository older than \
`age_days` days (default 7) and split them into "no reviewer assigned" and "review requested but \
pending". Checks the 20 oldest open PRs per call and says if more exist.

Use when: the user asks which PRs are stuck, waiting for review, blocked, need a reviewer, or \
where code review is slow.
Do not use when: the user just wants a list of PRs (use list_pull_requests), counts of merged \
PRs over time (use get_repository_health), or anything about issues. Read-only; it cannot \
request reviewers or approve."""

HEALTH_DESCRIPTION = """Report separate activity metrics for ONE allowed repository over the \
last `window_days` days (default 30): open issues and PRs, issues opened/closed, PRs \
opened/merged, median time to close and to merge, stale open issues and days since last push. \
Each metric has its own definition; there is no combined score.

Use when: the user asks how healthy, active or maintained a repository is, about trends, \
throughput or responsiveness, or wants a summary of recent activity.
Do not use when: the user wants the actual list of issues or PRs (use list_issues / \
list_pull_requests), specific stale issues (use detect_stale_issues), or static metadata like \
language or stars (use get_repository). Read-only."""


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def fmt_ts(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def search_ts(value: datetime) -> str:
    """Timestamp format GitHub search qualifiers accept (ISO 8601 with an explicit offset)."""
    return value.strftime("%Y-%m-%dT%H:%M:%S+00:00")


def days_between(later: datetime, earlier: datetime) -> float:
    return round((later - earlier).total_seconds() / 86400, 1)


def _clean_title(data: dict[str, Any]) -> str:
    return sanitize_untrusted(data.get("title") or "", TITLE_MAX_CHARS)[0] or ""


def register(server: MCPServer, rt: Runtime) -> None:
    @server.tool(
        name="detect_stale_issues",
        title="Detect stale issues",
        description=STALE_DESCRIPTION,
        annotations=READ_ONLY,
    )
    async def detect_stale_issues(
        owner: Owner, repo: Repo, inactive_days: Days = 30
    ) -> StaleIssuesResult:
        args = {"owner": owner, "repo": repo, "inactive_days": inactive_days}

        async def work() -> StaleIssuesResult:
            full_name = await rt.require_repo(owner, repo)
            now = rt.clock()
            cutoff = now - timedelta(days=inactive_days)
            stale: list[StaleIssue] = []
            scanned, reached_fresh, more_pages = 0, False, False

            for page in range(1, STALE_MAX_PAGES + 1):
                resp = await rt.github.get(
                    f"/repos/{full_name}/issues",
                    {
                        "state": "open",
                        "sort": "updated",
                        "direction": "asc",  # least recently updated first
                        "per_page": STALE_PAGE_SIZE,
                        "page": page,
                    },
                )
                items = resp.data if isinstance(resp.data, list) else []
                for item in items:
                    scanned += 1
                    if is_pull_request(item):
                        continue
                    updated = parse_ts(item["updated_at"])
                    if updated >= cutoff:
                        reached_fresh = True  # sorted ascending: everything after is fresher
                        break
                    stale.append(
                        StaleIssue(
                            number=int(item["number"]),
                            title=_clean_title(item),
                            labels=[lb.get("name", "") for lb in item.get("labels") or []],
                            updated_at=item["updated_at"],
                            days_inactive=days_between(now, updated),
                            html_url=item.get("html_url"),
                        )
                    )
                if reached_fresh or not resp.has_next:
                    break
                more_pages = page == STALE_MAX_PAGES

            warnings = []
            truncated = len(stale) > STALE_MAX_RESULTS
            if truncated:
                warnings.append(
                    f"Found more than {STALE_MAX_RESULTS} stale issues; showing the "
                    f"{STALE_MAX_RESULTS} least recently updated."
                )
            if more_pages and not reached_fresh:
                truncated = True
                warnings.append(
                    f"Scanned the {scanned} least recently updated open items; more stale "
                    "issues may exist beyond them."
                )
            return StaleIssuesResult(
                page=1,
                per_page=STALE_MAX_RESULTS,
                has_more=truncated,
                truncated=truncated,
                warnings=warnings,
                repository=full_name,
                rule=(
                    f"Open issue (not a pull request) whose updated_at is earlier than "
                    f"{fmt_ts(cutoff)}, i.e. no activity for more than {inactive_days} days. "
                    "updated_at changes on any comment, edit, label or state change."
                ),
                inactive_days=inactive_days,
                checked_at=fmt_ts(now),
                cutoff=fmt_ts(cutoff),
                scanned_items=scanned,
                stale_issues=stale[:STALE_MAX_RESULTS],
            )

        return await rt.run("detect_stale_issues", args, work)

    @server.tool(
        name="analyze_review_bottlenecks",
        title="Analyze review bottlenecks",
        description=REVIEW_DESCRIPTION,
        annotations=READ_ONLY,
    )
    async def analyze_review_bottlenecks(
        owner: Owner, repo: Repo, age_days: Days = 7
    ) -> ReviewBottlenecksResult:
        args = {"owner": owner, "repo": repo, "age_days": age_days}

        async def work() -> ReviewBottlenecksResult:
            full_name = await rt.require_repo(owner, repo)
            now = rt.clock()
            cutoff = now - timedelta(days=age_days)
            resp = await rt.github.get(
                f"/repos/{full_name}/pulls",
                {
                    "state": "open",
                    "sort": "created",
                    "direction": "asc",  # oldest first: those are the likeliest bottlenecks
                    "per_page": MAX_REVIEW_PRS,
                    "page": 1,
                },
            )
            prs = (resp.data if isinstance(resp.data, list) else [])[:MAX_REVIEW_PRS]
            no_reviewer, pending, reviewed = [], [], []
            drafts = younger = 0
            warnings: list[str] = []
            truncated = False

            for pr in prs:
                if pr.get("draft"):
                    drafts += 1
                    continue
                created = parse_ts(pr["created_at"])
                if created >= cutoff:
                    younger += 1
                    continue
                entry = BottleneckPullRequest(
                    number=int(pr["number"]),
                    title=_clean_title(pr),
                    author=(pr.get("user") or {}).get("login"),
                    created_at=pr["created_at"],
                    age_days=days_between(now, created),
                    requested_reviewers=[
                        u.get("login", "") for u in pr.get("requested_reviewers") or []
                    ],
                    requested_teams=[t.get("slug", "") for t in pr.get("requested_teams") or []],
                    html_url=pr.get("html_url"),
                )
                if entry.requested_reviewers or entry.requested_teams:
                    pending.append(entry)
                    continue
                # No open request. GitHub removes a reviewer from the request list once they
                # submit a review, so check whether anyone has reviewed already.
                try:
                    reviews = await rt.github.get(
                        f"/repos/{full_name}/pulls/{entry.number}/reviews", {"per_page": 1}
                    )
                except GitHubRateLimitError:
                    raise
                except GitHubError as exc:
                    truncated = True
                    warnings.append(f"Could not read reviews for PR #{entry.number}: {exc}")
                    continue
                if isinstance(reviews.data, list) and reviews.data:
                    reviewed.append(entry)
                else:
                    no_reviewer.append(entry)

            if resp.has_next:
                warnings.append(
                    f"Only the {MAX_REVIEW_PRS} oldest open PRs were checked; more open PRs exist."
                )
            return ReviewBottlenecksResult(
                page=1,
                per_page=MAX_REVIEW_PRS,
                has_more=resp.has_next,
                truncated=truncated or resp.has_next,
                warnings=warnings,
                repository=full_name,
                rule=(
                    f"Open, non-draft PR created before {fmt_ts(cutoff)} (older than {age_days} "
                    "days). 'no_reviewer_assigned' = no requested reviewers or teams and no "
                    "submitted reviews. 'review_requested_pending' = at least one requested "
                    "reviewer or team has not reviewed yet."
                ),
                age_days=age_days,
                checked_at=fmt_ts(now),
                cutoff=fmt_ts(cutoff),
                checked_pull_requests=len(prs),
                max_checked=MAX_REVIEW_PRS,
                more_pull_requests_exist=resp.has_next,
                skipped_drafts=drafts,
                younger_than_limit=younger,
                no_reviewer_assigned=no_reviewer,
                review_requested_pending=pending,
                reviewed_no_pending_request=reviewed,
            )

        return await rt.run("analyze_review_bottlenecks", args, work)

    @server.tool(
        name="get_repository_health",
        title="Repository health metrics",
        description=HEALTH_DESCRIPTION,
        annotations=READ_ONLY,
    )
    async def get_repository_health(
        owner: Owner, repo: Repo, window_days: Days = 30
    ) -> RepositoryHealthResult:
        args = {"owner": owner, "repo": repo, "window_days": window_days}

        async def work() -> RepositoryHealthResult:
            full_name = await rt.require_repo(owner, repo)
            now = rt.clock()
            start = now - timedelta(days=window_days)
            since = search_ts(start)
            scope = f"repo:{full_name}"
            metrics: list[HealthMetric] = []
            warnings: list[str] = []

            repository, _ = await fetch_repository(rt, full_name)

            async def search(q: str, per_page: int = 1) -> dict[str, Any]:
                resp = await rt.github.get(
                    "/search/issues", {"q": f"{q} {scope}", "per_page": per_page}
                )
                body = resp.data if isinstance(resp.data, dict) else {}
                if body.get("incomplete_results"):
                    warnings.append(f"GitHub returned incomplete results for: {q}")
                return body

            # Searches run one at a time; GitHub advises against concurrent search requests.
            specs = [
                ("open_issues", "is:issue is:open", "issues",
                 "Open issues now (pull requests excluded)."),
                ("open_pull_requests", "is:pr is:open", "pull requests",
                 "Open pull requests now, including drafts."),
                ("issues_opened", f"is:issue created:>={since}", "issues",
                 f"Issues created in the last {window_days} days."),
                ("issues_closed", f"is:issue is:closed closed:>={since}", "issues",
                 f"Issues closed in the last {window_days} days."),
                ("pull_requests_opened", f"is:pr created:>={since}", "pull requests",
                 f"Pull requests created in the last {window_days} days."),
                ("pull_requests_merged", f"is:pr is:merged merged:>={since}", "pull requests",
                 f"Pull requests merged in the last {window_days} days."),
                ("stale_open_issues", f"is:issue is:open updated:<{since}", "issues",
                 f"Open issues with no activity in the last {window_days} days."),
            ]  # fmt: skip
            samples: dict[str, list[dict[str, Any]]] = {}
            failed_metrics = 0
            for name, query, unit, definition in specs:
                sample = name in {"issues_closed", "pull_requests_merged"}
                try:
                    body = await search(query, HEALTH_SAMPLE_SIZE if sample else 1)
                except GitHubRateLimitError:
                    raise
                except GitHubError as exc:
                    failed_metrics += 1
                    warnings.append(f"Metric {name} unavailable: {exc}")
                    metrics.append(HealthMetric(name=name, value=None, unit=unit,
                                                definition=definition))  # fmt: skip
                    continue
                metrics.append(
                    HealthMetric(
                        name=name,
                        value=int(body.get("total_count") or 0),
                        unit=unit,
                        definition=definition,
                    )
                )
                if sample:
                    samples[name] = list(body.get("items") or [])

            if failed_metrics == len(specs):
                raise ToolError("Could not compute any health metric; GitHub search failed.")

            def median_days(
                items: list[dict[str, Any]], end_field: str
            ) -> tuple[float | None, int]:
                durations = []
                for it in items:
                    end = (
                        (it.get("pull_request") or {}).get("merged_at")
                        if end_field == "merged_at"
                        else it.get(end_field)
                    )
                    if end and it.get("created_at"):
                        durations.append(days_between(parse_ts(end), parse_ts(it["created_at"])))
                if not durations:
                    return None, 0
                return round(statistics.median(durations), 1), len(durations)

            for name, source, field, label in [
                ("median_days_to_close_issue", "issues_closed", "closed_at", "issues closed"),
                ("median_days_to_merge_pr", "pull_requests_merged", "merged_at", "PRs merged"),
            ]:
                if source not in samples:
                    continue
                value, n = median_days(samples[source], field)
                total = next(m.value for m in metrics if m.name == source)
                definition = (
                    f"Median of (closed/merged time − created time) for {label} in the last "
                    f"{window_days} days."
                )
                if isinstance(total, int) and total > n:
                    definition += f" Based on a sample of {n} of {total}."
                metrics.append(
                    HealthMetric(
                        name=name, value=value, unit="days", definition=definition, sample_size=n
                    )
                )

            pushed = repository.pushed_at
            metrics.append(
                HealthMetric(
                    name="days_since_last_push",
                    value=days_between(now, parse_ts(pushed)) if pushed else None,
                    unit="days",
                    definition="Days since the last push to any branch (GitHub pushed_at).",
                )
            )
            if repository.archived:
                warnings.append("This repository is archived (read-only on GitHub).")

            return RepositoryHealthResult(
                page=1,
                per_page=len(metrics),
                has_more=False,
                truncated=failed_metrics > 0,
                warnings=warnings,
                repository=full_name,
                window_days=window_days,
                window_start=fmt_ts(start),
                checked_at=fmt_ts(now),
                metrics=metrics,
            )

        return await rt.run("get_repository_health", args, work)
