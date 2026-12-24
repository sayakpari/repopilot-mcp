from conftest import error_text


async def test_get_repository_returns_selected_metadata(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
    assert result.is_error is False
    data = result.structured_content
    repo = data["repository"]
    assert repo["full_name"] == "acme/webapp"
    assert repo["language"] == "TypeScript"
    assert repo["stars"] == 128
    assert repo["visibility"] == "public"
    assert repo["license"] == "MIT"
    for key in ("page", "per_page", "has_more", "truncated", "warnings"):
        assert key in data
    # Only selected fields: no raw GitHub payload keys leak through.
    assert "owner" not in repo and "stargazers_count" not in repo


async def test_owner_and_repo_are_case_insensitive(make_client):
    async with make_client() as (client, _):
        result = await client.call_tool("get_repository", {"owner": "ACME", "repo": "WebApp"})
    assert result.is_error is False


async def test_repository_not_in_allowlist_is_blocked_before_github(make_client, fake):
    async with make_client() as (client, _):
        result = await client.call_tool("get_repository", {"owner": "other", "repo": "not-allowed"})
    assert result.is_error is True
    assert "not in the allowlist" in error_text(result)
    assert fake.requests == []


async def test_empty_allowlist_blocks_with_help(make_client, fake):
    async with make_client(repos="") as (client, _):
        result = await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
    assert result.is_error is True
    assert "REPOPILOT_ALLOWED_REPOS" in error_text(result)
    assert fake.requests == []


async def test_github_404_is_a_tool_error(make_client, fake):
    del fake.repos["acme/api"]
    async with make_client() as (client, _):
        result = await client.call_tool("get_repository", {"owner": "acme", "repo": "api"})
    assert result.is_error is True
    assert "404" in error_text(result)


async def test_rate_limit_message_has_wait_time(make_client, fake):
    fake.failures["/repos/acme/webapp"] = (429, {"retry-after": "90"})
    async with make_client() as (client, _):
        result = await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
    assert result.is_error is True
    assert "rate limit" in error_text(result).lower()
    assert "90 seconds" in error_text(result)


async def test_invalid_names_are_rejected(make_client, fake):
    async with make_client() as (client, _):
        for owner, repo in [("acme", "../api"), ("acme/x", "webapp"), ("", "webapp")]:
            result = await client.call_tool("get_repository", {"owner": owner, "repo": repo})
            assert result.is_error is True
    assert fake.requests == []


async def test_renamed_repository_outside_allowlist_is_blocked(make_client, fake):
    fake.repos["acme/webapp"] = dict(fake.repos["other/not-allowed"])
    async with make_client() as (client, _):
        result = await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
    assert result.is_error is True
    assert "not in the allowlist" in error_text(result)


async def test_tool_is_listed_with_read_only_annotation_and_guidance(make_client):
    async with make_client() as (client, _):
        tools = (await client.list_tools()).tools
    tool = next(t for t in tools if t.name == "get_repository")
    assert tool.annotations.read_only_hint is True
    assert tool.annotations.destructive_hint is False
    assert "Use when" in tool.description
    assert "Do not use when" in tool.description
    assert tool.output_schema is not None
