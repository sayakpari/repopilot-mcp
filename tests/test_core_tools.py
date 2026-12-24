"""Stage 3: list_repositories, list_issues, search_issues, list_pull_requests and the allowlist."""

from __future__ import annotations

import pytest

from conftest import error_text
from fake_github import API, issue_json

ENVELOPE = ("page", "per_page", "has_more", "truncated", "warnings")


def _search_queries(fake) -> list[str]:
    return [params["q"] for _, path, params in fake.requests if path == "/search/issues"]


# --- list_repositories ---------------------------------------------------------------------


async def test_list_repositories_returns_only_allowlisted(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool("list_repositories", {})
    data = result.structured_content
    assert result.is_error is False
    names = [r["full_name"] for r in data["repositories"]]
    assert names == ["acme/api", "acme/archive-old", "acme/webapp"]
    assert "acme/secret-internal" not in names and "other/not-allowed" not in names
    assert data["total_allowed"] == 3
    assert all(k in data for k in ENVELOPE)


async def test_list_repositories_pagination(make_client):
    async with make_client() as (client, _):
        first = (await client.call_tool("list_repositories", {"per_page": 2})).structured_content
        second = (
            await client.call_tool("list_repositories", {"page": 2, "per_page": 2})
        ).structured_content
    assert [r["full_name"] for r in first["repositories"]] == ["acme/api", "acme/archive-old"]
    assert first["has_more"] is True
    assert [r["full_name"] for r in second["repositories"]] == ["acme/webapp"]
    assert second["has_more"] is False


async def test_list_repositories_partial_failure_names_the_failed_repo(make_client, fake):
    fake.failures["/repos/acme/api"] = (500, {})
    async with make_client() as (client, _):
        result = await client.call_tool("list_repositories", {})
    data = result.structured_content
    assert result.is_error is False
    assert [r["full_name"] for r in data["repositories"]] == ["acme/archive-old", "acme/webapp"]
    assert data["failed_repositories"][0]["repository"] == "acme/api"
    assert data["truncated"] is True
    assert any("acme/api" in w for w in data["warnings"])


async def test_list_repositories_all_failed_is_an_error(make_client, fake):
    fake.failures["/repos/"] = (401, {})
    async with make_client() as (client, _):
        result = await client.call_tool("list_repositories", {})
    assert result.is_error is True
    assert "401" in error_text(result)


async def test_list_repositories_empty_allowlist(make_client):
    async with make_client(repos="") as (client, _):
        result = await client.call_tool("list_repositories", {})
    assert result.is_error is True
    assert "REPOPILOT_ALLOWED_REPOS" in error_text(result)


@pytest.mark.parametrize("per_page", [0, 51, 1000])
async def test_per_page_limits_are_enforced(make_client, fake, per_page):
    async with make_client() as (client, _):
        for tool, extra in [
            ("list_repositories", {}),
            ("list_issues", {"owner": "acme", "repo": "api"}),
            ("list_pull_requests", {"owner": "acme", "repo": "api"}),
            ("search_issues", {"query": "bug"}),
        ]:
            result = await client.call_tool(tool, {**extra, "per_page": per_page})
            assert result.is_error is True, tool
    assert fake.requests == []


# --- list_issues -----------------------------------------------------------------------------


async def test_list_issues_excludes_pull_requests_and_warns(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "list_issues", {"owner": "acme", "repo": "webapp", "state": "all", "per_page": 50}
        )
    data = result.structured_content
    numbers = [i["number"] for i in data["issues"]]
    assert 6 not in numbers and 13 not in numbers  # PRs
    assert set(numbers) == {1, 2, 3, 4, 5, 7, 8, 9, 11, 12}
    assert any("pull request" in w for w in data["warnings"])


async def test_list_issues_filters_state_and_labels(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "list_issues", {"owner": "acme", "repo": "webapp", "labels": ["bug"]}
        )
    numbers = {i["number"] for i in result.structured_content["issues"]}
    assert numbers == {1, 4, 8, 11}
    params = fake.requests[-1][2]
    assert params["state"] == "open" and params["labels"] == "bug"


async def test_list_issues_default_per_page_is_20_and_has_more(make_client, fake):
    fake.issues["acme/api"] = [
        issue_json(
            "acme/api",
            (
                n,
                f"Issue {n}",
                "open",
                [],
                "x",
                f"2026-10-{n:02d}T00:00:00Z",
                f"2026-10-{n:02d}T00:00:00Z",
                None,
                0,
                "",
            ),
        )
        for n in range(1, 26)
    ]
    async with make_client() as (client, _):
        result = await client.call_tool("list_issues", {"owner": "acme", "repo": "api"})
    data = result.structured_content
    assert data["per_page"] == 20
    assert fake.requests[-1][2]["per_page"] == "20"
    assert data["has_more"] is True


async def test_list_issues_body_is_only_a_preview(make_client, fake):
    fake.issues["acme/api"][0]["body"] = "x" * 5000
    async with make_client() as (client, _):
        result = await client.call_tool("list_issues", {"owner": "acme", "repo": "api"})
    previews = [i["body_preview"] for i in result.structured_content["issues"]]
    assert max(len(p or "") for p in previews) <= 280


async def test_list_issues_blocked_repo(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool("list_issues", {"owner": "acme", "repo": "secret-internal"})
    assert result.is_error is True
    assert fake.requests == []


async def test_list_issues_403_permission_error(make_client, fake):
    fake.failures["/repos/acme/api/issues"] = (403, {})
    async with make_client() as (client, _):
        result = await client.call_tool("list_issues", {"owner": "acme", "repo": "api"})
    assert result.is_error is True
    assert "denied access" in error_text(result)
    assert "rate limit" not in error_text(result).lower()


# --- search_issues ---------------------------------------------------------------------------


async def test_search_adds_allowed_repos_and_is_issue(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool("search_issues", {"query": "login"})
    data = result.structured_content
    assert result.is_error is False
    q = _search_queries(fake)[-1]
    assert "is:issue" in q
    for repo in ("acme/webapp", "acme/api", "acme/archive-old"):
        assert f"repo:{repo}" in q
    found = {(i["repository"], i["number"]) for i in data["issues"]}
    # webapp#1 and api#4 match on title; api#3 matches on its body ("device-flow login").
    assert found == {("acme/webapp", 1), ("acme/api", 3), ("acme/api", 4)}
    assert data["searched_repositories"] == ["acme/api", "acme/archive-old", "acme/webapp"]


@pytest.mark.parametrize(
    "query",
    [
        "password repo:other/not-allowed",
        "org:other secrets",
        "user:zed",
        "REPO:other/not-allowed",
        "login -repo:acme/api",
        "x repo :other/not-allowed",
        "(bug OR repo:other/x)",
    ],
)
async def test_search_rejects_scope_qualifiers(make_client, fake, query):
    async with make_client() as (client, _):
        result = await client.call_tool("search_issues", {"query": query})
    assert result.is_error is True
    assert "repo:" in error_text(result)
    assert _search_queries(fake) == []


async def test_search_query_length_limit(make_client, fake):
    async with make_client() as (client, _):
        ok = await client.call_tool("search_issues", {"query": "a" * 200})
        too_long = await client.call_tool("search_issues", {"query": "a" * 201})
    assert ok.is_error is False
    assert too_long.is_error is True
    assert len(_search_queries(fake)) == 1


async def test_search_drops_results_from_outside_the_allowlist(make_client, fake):
    leaked = issue_json(
        "other/not-allowed",
        (
            1,
            "login secret",
            "open",
            [],
            "zed",
            "2026-11-01T00:00:00Z",
            "2026-11-01T00:00:00Z",
            None,
            0,
            "",
        ),
    )
    weird = dict(leaked, repository_url="https://evil.example/repos/acme/webapp")
    fake.extra_search_items = [leaked, weird]
    async with make_client() as (client, _):
        result = await client.call_tool("search_issues", {"query": "login"})
    data = result.structured_content
    assert {i["repository"] for i in data["issues"]} <= {"acme/webapp", "acme/api"}
    assert all("secret" not in i["title"] for i in data["issues"])
    assert data["truncated"] is True
    assert any("outside the allowed" in w for w in data["warnings"])


async def test_search_state_and_labels_qualifiers(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "search_issues", {"query": "login", "state": "closed", "labels": ["security"]}
        )
    q = _search_queries(fake)[-1]
    assert "is:closed" in q and 'label:"security"' in q
    assert [(i["repository"], i["number"]) for i in result.structured_content["issues"]] == [
        ("acme/api", 4)
    ]


async def test_search_one_repo_failing_returns_others_and_names_it(make_client, fake):
    # The fake answers 422 to any search naming a repo it cannot see (like GitHub does).
    del fake.repos["acme/archive-old"]
    async with make_client() as (client, _):
        result = await client.call_tool("search_issues", {"query": "login"})
    data = result.structured_content
    assert result.is_error is False
    assert data["failed_repositories"][0]["repository"] == "acme/archive-old"
    assert "acme/archive-old" not in data["searched_repositories"]
    assert {i["repository"] for i in data["issues"]} == {"acme/webapp", "acme/api"}
    assert data["truncated"] is True
    assert "repo:acme/archive-old" not in _search_queries(fake)[-1]


async def test_search_rate_limit_is_an_error_with_wait(make_client, fake):
    fake.failures["/search/issues"] = (
        403,
        {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9999999999"},
    )
    async with make_client() as (client, _):
        result = await client.call_tool("search_issues", {"query": "login"})
    assert result.is_error is True
    assert "rate limit" in error_text(result).lower()


async def test_search_has_more_respects_1000_cap(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool("search_issues", {"query": "x", "page": 21, "per_page": 50})
    assert result.is_error is True
    assert "1000" in error_text(result)


async def test_search_sanitises_hidden_characters(make_client, fake):
    fake.issues["acme/api"][0]["title"] = "Rate\u200b limiter\u202e evil\x1b[31m"
    async with make_client() as (client, _):
        result = await client.call_tool("search_issues", {"query": "limiter"})
    title = next(i["title"] for i in result.structured_content["issues"] if i["number"] == 1)
    assert "\u200b" not in title and "\u202e" not in title and "\x1b" not in title


# --- list_pull_requests ------------------------------------------------------------------------


async def test_list_pull_requests_open(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool("list_pull_requests", {"owner": "acme", "repo": "webapp"})
    data = result.structured_content
    numbers = [p["number"] for p in data["pull_requests"]]
    assert numbers == [17, 6, 14, 13, 15, 10]  # newest created first
    pr13 = next(p for p in data["pull_requests"] if p["number"] == 13)
    assert pr13["requested_reviewers"] == ["bob"]
    pr10 = next(p for p in data["pull_requests"] if p["number"] == 10)
    assert pr10["draft"] is True
    assert all(k in data for k in ENVELOPE)


async def test_list_pull_requests_closed_shows_merged(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "list_pull_requests", {"owner": "acme", "repo": "webapp", "state": "closed"}
        )
    merged = {p["number"]: p["merged"] for p in result.structured_content["pull_requests"]}
    assert merged == {16: True, 18: True, 19: False}


async def test_list_pull_requests_pagination(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "list_pull_requests",
            {"owner": "acme", "repo": "webapp", "state": "all", "per_page": 5},
        )
    assert result.structured_content["has_more"] is True
    assert len(result.structured_content["pull_requests"]) == 5


async def test_list_pull_requests_blocked(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool(
            "list_pull_requests", {"owner": "other", "repo": "not-allowed"}
        )
    assert result.is_error is True
    assert fake.requests == []


# --- tool catalogue ------------------------------------------------------------------------------


async def test_all_registered_tools_are_read_only_with_guidance(make_client):
    async with make_client() as (client, _):
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} >= {
        "list_repositories",
        "get_repository",
        "list_issues",
        "search_issues",
        "list_pull_requests",
    }
    for tool in tools:
        assert tool.annotations.read_only_hint is True, tool.name
        assert tool.annotations.destructive_hint is False, tool.name
        assert "Use when" in tool.description and "Do not use when" in tool.description


def test_url_parsing_helper():
    from repopilot.policy import repo_from_api_url

    assert repo_from_api_url(f"{API}/repos/Acme/WebApp") == "acme/webapp"
    assert repo_from_api_url("https://evil.example/repos/acme/webapp") is None
    assert repo_from_api_url(f"{API}/repos/acme/webapp/extra") is None
