"""Stage 4: analysis tools, including exact boundary tests. 'Now' is fixed at 2026-12-01T12:00Z."""

from __future__ import annotations

import pytest

from conftest import error_text
from fake_github import issue_json


def _issue(n, updated, *, state="open", created="2026-01-01T00:00:00Z"):
    return issue_json("acme/api", (n, f"Issue {n}", state, [], "x", created, updated, None, 0, ""))


def _pr_row(n, created, *, draft=False, reviewers=(), teams=(), reviews=()):
    return (n, f"PR {n}", "open", draft, "x", list(reviewers), list(teams), created, created,
            None, None, list(reviews))  # fmt: skip


def metric(data, name):
    return next(m for m in data["metrics"] if m["name"] == name)


# --- detect_stale_issues -----------------------------------------------------------------------


async def test_stale_issues_fixture(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool("detect_stale_issues", {"owner": "acme", "repo": "webapp"})
    data = result.structured_content
    assert result.is_error is False
    assert [i["number"] for i in data["stale_issues"]] == [11, 2, 4, 5]  # least recent first
    assert data["cutoff"] == "2026-11-01T12:00:00Z"
    assert data["checked_at"] == "2026-12-01T12:00:00Z"
    assert "updated_at" in data["rule"] and "2026-11-01T12:00:00Z" in data["rule"]
    five = next(i for i in data["stale_issues"] if i["number"] == 5)
    assert five["updated_at"] == "2026-10-31T12:00:00Z"
    assert five["days_inactive"] == 31.0
    # Sorted by updated ascending from GitHub; PR #10 (old) must not appear.
    params = fake.requests[-1][2]
    assert params["sort"] == "updated" and params["direction"] == "asc"


async def test_stale_boundary_exactly_at_cutoff_is_not_stale(make_client, fake):
    fake.issues["acme/api"] = [
        _issue(1, "2026-11-01T11:59:59Z"),  # 1 s before cutoff -> stale
        _issue(2, "2026-11-01T12:00:00Z"),  # exactly at cutoff -> not stale
        _issue(3, "2026-11-01T12:00:01Z"),  # 1 s after -> not stale
    ]
    fake.pull_rows["acme/api"] = []
    async with make_client() as (client, _):
        result = await client.call_tool(
            "detect_stale_issues", {"owner": "acme", "repo": "api", "inactive_days": 30}
        )
    assert [i["number"] for i in result.structured_content["stale_issues"]] == [1]


async def test_stale_custom_days_and_no_results(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "detect_stale_issues", {"owner": "acme", "repo": "webapp", "inactive_days": 365}
        )
    data = result.structured_content
    assert data["stale_issues"] == []
    assert data["inactive_days"] == 365
    assert data["has_more"] is False and data["truncated"] is False


@pytest.mark.parametrize("days", [0, -1, 366])
async def test_stale_days_out_of_range(make_client, fake, days):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "detect_stale_issues", {"owner": "acme", "repo": "webapp", "inactive_days": days}
        )
    assert result.is_error is True
    assert fake.requests == []


async def test_stale_more_than_scan_limit_is_reported(make_client, fake):
    fake.issues["acme/api"] = [
        _issue(n, f"2025-{(n % 12) + 1:02d}-01T00:00:00Z") for n in range(1, 201)
    ]
    fake.pull_rows["acme/api"] = []
    async with make_client() as (client, _):
        result = await client.call_tool("detect_stale_issues", {"owner": "acme", "repo": "api"})
    data = result.structured_content
    assert len(data["stale_issues"]) == 50
    assert data["truncated"] is True and data["has_more"] is True
    assert data["scanned_items"] == 150
    assert len(data["warnings"]) == 2


async def test_stale_blocked_repo(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "detect_stale_issues", {"owner": "acme", "repo": "secret-internal"}
        )
    assert result.is_error is True
    assert fake.requests == []


# --- analyze_review_bottlenecks ------------------------------------------------------------------


async def test_review_bottlenecks_fixture(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "analyze_review_bottlenecks", {"owner": "acme", "repo": "webapp"}
        )
    data = result.structured_content
    assert result.is_error is False
    assert [p["number"] for p in data["no_reviewer_assigned"]] == [6]
    assert [p["number"] for p in data["review_requested_pending"]] == [13, 14]
    assert [p["number"] for p in data["reviewed_no_pending_request"]] == [15]
    assert data["skipped_drafts"] == 1
    assert data["younger_than_limit"] == 1
    assert data["checked_pull_requests"] == 6
    assert data["more_pull_requests_exist"] is False
    assert data["cutoff"] == "2026-11-24T12:00:00Z"
    pr14 = next(p for p in data["review_requested_pending"] if p["number"] == 14)
    assert pr14["requested_teams"] == ["frontend"]


async def test_review_age_boundary(make_client, fake):
    fake.pull_rows["acme/api"] = [
        _pr_row(1, "2026-11-24T11:59:59Z"),  # older than 7 days -> counted
        _pr_row(2, "2026-11-24T12:00:00Z"),  # exactly 7 days -> not older
        _pr_row(3, "2026-11-24T12:00:01Z"),
    ]
    async with make_client() as (client, _):
        result = await client.call_tool(
            "analyze_review_bottlenecks", {"owner": "acme", "repo": "api", "age_days": 7}
        )
    data = result.structured_content
    assert [p["number"] for p in data["no_reviewer_assigned"]] == [1]
    assert data["younger_than_limit"] == 2


async def test_review_checks_at_most_20_and_says_more_exist(make_client, fake):
    fake.pull_rows["acme/api"] = [
        _pr_row(n, f"2026-0{1 + n // 10}-{(n % 10) + 1:02d}T00:00:00Z") for n in range(1, 26)
    ]
    async with make_client() as (client, _):
        result = await client.call_tool(
            "analyze_review_bottlenecks", {"owner": "acme", "repo": "api"}
        )
    data = result.structured_content
    assert data["checked_pull_requests"] == 20
    assert data["max_checked"] == 20
    assert data["more_pull_requests_exist"] is True
    assert data["has_more"] is True
    assert any("20 oldest" in w for w in data["warnings"])
    review_calls = [p for _, p, _ in fake.requests if p.endswith("/reviews")]
    assert len(review_calls) <= 20


async def test_review_drafts_skipped_even_when_old(make_client, fake):
    fake.pull_rows["acme/api"] = [_pr_row(1, "2025-01-01T00:00:00Z", draft=True)]
    async with make_client() as (client, _):
        result = await client.call_tool(
            "analyze_review_bottlenecks", {"owner": "acme", "repo": "api"}
        )
    data = result.structured_content
    assert data["skipped_drafts"] == 1
    assert data["no_reviewer_assigned"] == [] and data["review_requested_pending"] == []


async def test_review_reviews_endpoint_failure_is_reported_not_hidden(make_client, fake):
    fake.failures["/repos/acme/api/pulls/9/reviews"] = (500, {})
    async with make_client() as (client, _):
        result = await client.call_tool(
            "analyze_review_bottlenecks", {"owner": "acme", "repo": "api"}
        )
    data = result.structured_content
    assert result.is_error is False
    assert data["truncated"] is True
    assert any("#9" in w for w in data["warnings"])
    assert [p["number"] for p in data["review_requested_pending"]] == [6]


# --- get_repository_health ----------------------------------------------------------------------


async def test_health_metrics_fixture(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "get_repository_health", {"owner": "acme", "repo": "webapp"}
        )
    data = result.structured_content
    assert result.is_error is False
    assert metric(data, "open_issues")["value"] == 8
    assert metric(data, "open_pull_requests")["value"] == 6
    assert metric(data, "issues_opened")["value"] == 4
    assert metric(data, "issues_closed")["value"] == 2
    assert metric(data, "pull_requests_opened")["value"] == 7
    assert metric(data, "pull_requests_merged")["value"] == 2
    assert metric(data, "stale_open_issues")["value"] == 4
    assert metric(data, "median_days_to_close_issue")["value"] == 23.5
    assert metric(data, "median_days_to_merge_pr")["value"] == 4.5
    assert metric(data, "days_since_last_push")["value"] == 0.8
    assert data["window_start"] == "2026-11-01T12:00:00Z"
    assert all(m["definition"] for m in data["metrics"])
    assert "score" not in {m["name"] for m in data["metrics"]}
    assert "single score" in data["note"]
    # Every search is scoped to exactly this repository.
    for _, path, params in fake.requests:
        if path == "/search/issues":
            assert params["q"].endswith("repo:acme/webapp")


async def test_health_window_boundary(make_client, fake):
    fake.issues["acme/api"] = [
        _issue(1, "2026-11-24T11:59:59Z", created="2026-11-24T11:59:59Z"),
        _issue(2, "2026-11-24T12:00:00Z", created="2026-11-24T12:00:00Z"),
    ]
    fake.pull_rows["acme/api"] = []
    async with make_client() as (client, _):
        result = await client.call_tool(
            "get_repository_health", {"owner": "acme", "repo": "api", "window_days": 7}
        )
    data = result.structured_content
    assert metric(data, "issues_opened")["value"] == 1  # created >= window start
    assert metric(data, "stale_open_issues")["value"] == 1  # updated < window start


async def test_health_partial_failure_is_reported(make_client, fake):
    calls = {"n": 0}
    original = fake._search

    def flaky(params, path):
        calls["n"] += 1
        if "is:merged" in params.get("q", ""):
            return 422, {"message": "Validation Failed"}, {}
        return original(params, path)

    fake._search = flaky
    async with make_client() as (client, _):
        result = await client.call_tool("get_repository_health", {"owner": "acme", "repo": "api"})
    data = result.structured_content
    assert result.is_error is False
    assert metric(data, "pull_requests_merged")["value"] is None
    assert data["truncated"] is True
    assert any("pull_requests_merged" in w for w in data["warnings"])
    assert "median_days_to_merge_pr" not in {m["name"] for m in data["metrics"]}


async def test_health_all_searches_failing_is_an_error(make_client, fake):
    fake.failures["/search/issues"] = (422, {})
    async with make_client() as (client, _):
        result = await client.call_tool("get_repository_health", {"owner": "acme", "repo": "api"})
    assert result.is_error is True


async def test_health_rate_limit_is_an_error(make_client, fake):
    fake.failures["/search/issues"] = (429, {"retry-after": "45"})
    async with make_client() as (client, _):
        result = await client.call_tool("get_repository_health", {"owner": "acme", "repo": "api"})
    assert result.is_error is True
    assert "45 seconds" in error_text(result)


async def test_health_archived_repo_warns(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "get_repository_health", {"owner": "acme", "repo": "archive-old"}
        )
    data = result.structured_content
    assert any("archived" in w for w in data["warnings"])
    assert metric(data, "median_days_to_close_issue")["value"] is None


async def test_eight_tools_registered(make_client):
    async with make_client() as (client, _):
        tools = (await client.list_tools()).tools
    assert sorted(t.name for t in tools) == [
        "analyze_review_bottlenecks",
        "detect_stale_issues",
        "get_repository",
        "get_repository_health",
        "list_issues",
        "list_pull_requests",
        "list_repositories",
        "search_issues",
    ]
    assert all(t.annotations.read_only_hint for t in tools)
