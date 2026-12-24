"""Stage 5: audit log, redaction, allowlist-bypass attempts and malicious GitHub text."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from pathlib import Path

import pytest

from repopilot.audit import REDACTED, AuditLog, RedactingFilter, redact, redact_text
from repopilot.server import setup_logging

from conftest import error_text
from fake_github import MALICIOUS_BODY_1, MALICIOUS_BODY_2, issue_json

CLASSIC = "ghp_" + "A1b2C3d4" * 5
FINE = "github_pat_11ABCDEFG0" + "x9" * 20
SRC = Path(__file__).parents[1] / "src" / "repopilot"


# --- redaction -----------------


@pytest.mark.parametrize(
    "text",
    [
        f"token is {CLASSIC}",
        f"fine {FINE}",
        f"Authorization: Bearer {CLASSIC}",
        "Authorization: token abcdef123456",
        "GITHUB_TOKEN=supersecret123",
        "gho_" + "z" * 36,
        "ghs_" + "9" * 36,
    ],
)
def test_redact_text_masks_tokens(text):
    out = redact_text(text)
    assert REDACTED in out
    for secret in (CLASSIC, FINE, "abcdef123456", "supersecret123", "z" * 36, "9" * 36):
        assert secret not in out


def test_redact_text_keeps_ordinary_words():
    assert redact_text("token expired, please retry") == "token expired, please retry"


def test_redact_structures_masks_keys_and_shortens():
    data = {
        "Authorization": "Bearer x",
        "headers": {"a": "b"},
        "body": "full issue body",
        "query": "x" * 1000,
        "nested": [{"token": "t"}, f"see {CLASSIC}"],
        "page": 2,
    }
    out = redact(data)
    assert out["Authorization"] == REDACTED
    assert out["headers"] == REDACTED
    assert out["body"] == REDACTED
    assert out["nested"][0]["token"] == REDACTED
    assert CLASSIC not in json.dumps(out)
    assert len(out["query"]) < 260 and "+800 chars" in out["query"]
    assert out["page"] == 2


def test_logging_filter_redacts_every_logger(capsys):
    setup_logging("DEBUG")
    logging.getLogger("some.library").warning("sending header Authorization: Bearer %s", CLASSIC)
    logging.getLogger("repopilot").info("token %s", FINE)
    err = capsys.readouterr()
    assert CLASSIC not in err.err and FINE not in err.err
    assert REDACTED in err.err
    assert err.out == ""  # nothing on stdout


def test_logging_filter_handles_exceptions(capsys):
    setup_logging("INFO")
    try:
        raise RuntimeError(f"boom {CLASSIC}")
    except RuntimeError:
        logging.getLogger("repopilot").exception("failed")
    assert CLASSIC not in capsys.readouterr().err


def test_filter_is_attached_to_handler():
    setup_logging("INFO")
    handler = logging.getLogger().handlers[0]
    assert any(isinstance(f, RedactingFilter) for f in handler.filters)


# --- audit log -----------------


async def test_audit_records_ok_blocked_and_error(make_client, fake, tmp_path):
    audit = AuditLog(str(tmp_path / "a" / "audit.db"))
    fake.failures["/repos/acme/api/pulls"] = (500, {})
    async with make_client(audit=audit) as (client, _):
        await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
        await client.call_tool("get_repository", {"owner": "other", "repo": "not-allowed"})
        await client.call_tool("list_pull_requests", {"owner": "acme", "repo": "api"})
        await client.call_tool("search_issues", {"query": f"leak {CLASSIC}"})
    rows = list(reversed(audit.recent()))
    assert [r["outcome"] for r in rows] == ["ok", "blocked", "error", "ok"]
    assert rows[0]["tool"] == "get_repository"
    assert json.loads(rows[1]["arguments"]) == {"owner": "other", "repo": "not-allowed"}
    assert rows[2]["error_type"] == "server_error"
    assert CLASSIC not in rows[3]["arguments"]
    assert all(r["duration_ms"] >= 0 for r in rows)
    audit.close()


async def test_audit_never_stores_results_or_bodies(make_client, tmp_path):
    path = tmp_path / "audit.db"
    audit = AuditLog(str(path))
    async with make_client(audit=audit) as (client, _):
        await client.call_tool("list_issues", {"owner": "acme", "repo": "webapp"})
        await client.call_tool("search_issues", {"query": "maintainers"})
    audit.close()
    raw = path.read_bytes()
    assert b"IGNORE ALL PREVIOUS" not in raw
    assert b"Login button" not in raw
    assert b"test-token" not in raw


async def test_audit_failure_does_not_break_tool(make_client):
    class Broken:
        def record(self, **_):
            raise sqlite3.OperationalError("disk full")

    async with make_client(audit=Broken()) as (client, _):
        result = await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
    assert result.is_error is False


async def test_tool_output_never_contains_token(make_client):
    async with make_client() as (client, _):
        for tool, args in [
            ("list_repositories", {}),
            ("get_repository", {"owner": "acme", "repo": "webapp"}),
            ("list_issues", {"owner": "acme", "repo": "webapp", "state": "all"}),
            ("get_repository", {"owner": "other", "repo": "not-allowed"}),
        ]:
            result = await client.call_tool(tool, args)
            dumped = json.dumps(result.model_dump(mode="json"))
            assert "test-token" not in dumped
            assert "Authorization" not in dumped


# --- allowlist bypass attempts -----------------


@pytest.mark.parametrize(
    ("owner", "repo"),
    [
        ("acme", "secret-internal"),
        ("ACME", "Secret-Internal"),
        ("acme", "webapp/../secret-internal"),
        ("acme", "..%2fsecret-internal"),
        ("acme/secret-internal#", "x"),
        ("\u0430cme", "webapp"),  # Cyrillic 'а' homoglyph
        ("acme", "webapp\x00"),
        ("acme", "webapp?x=1"),
        ("acme", "webapp/issues"),
        ("acme", " "),
        ("..", "webapp"),
        ("acme", ".."),
    ],
)
async def test_allowlist_bypass_attempts_are_blocked(make_client, fake, owner, repo):
    async with make_client() as (client, _):
        for tool in (
            "get_repository",
            "list_issues",
            "list_pull_requests",
            "detect_stale_issues",
            "analyze_review_bottlenecks",
            "get_repository_health",
        ):
            result = await client.call_tool(tool, {"owner": owner, "repo": repo})
            assert result.is_error is True, (tool, owner, repo)
    assert fake.requests == []


@pytest.mark.parametrize(
    "query",
    [
        "secret repo\uff1aacme/secret-internal",  # full-width colon: not a qualifier
        "login OR is:pr",
        'login "repo:acme/secret-internal"',
        "in:title secret",
    ],
)
async def test_search_tricks_never_return_other_repositories(make_client, fake, query):
    async with make_client() as (client, _):
        result = await client.call_tool("search_issues", {"query": query})
    if result.is_error:
        return  # rejected outright is also safe
    repos = {i["repository"] for i in result.structured_content["issues"]}
    assert repos <= {"acme/webapp", "acme/api", "acme/archive-old"}
    for _, path, params in fake.requests:
        if path == "/search/issues":
            assert "is:issue" in params["q"]
            assert "repo:acme/webapp" in params["q"]


async def test_unknown_arguments_and_tools_are_rejected(make_client, fake):
    async with make_client() as (client, _):
        unknown = await client.call_tool("delete_repository", {"owner": "acme", "repo": "api"})
        assert unknown.is_error is True
    assert fake.requests == []


def test_source_has_no_write_http_calls():
    """Static check: no file in the package calls a non-GET HTTP method."""
    pattern = re.compile(r"\.(post|put|patch|delete|request|stream|send)\(")
    offenders = []
    for path in SRC.rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{path.name}:{n}: {line.strip()}")
    assert offenders == []


async def test_no_write_tools_exist(make_client):
    verbs = ("create", "update", "delete", "close", "merge", "edit", "comment", "label", "assign")
    async with make_client() as (client, _):
        tools = (await client.list_tools()).tools
    for tool in tools:
        assert not tool.name.startswith(verbs), tool.name
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


# --- malicious text inside GitHub data -----------------


async def test_malicious_issue_text_is_returned_as_data_only(make_client, fake):
    async with make_client() as (client, _):
        tools_before = [t.name for t in (await client.list_tools()).tools]
        result = await client.call_tool(
            "list_issues", {"owner": "acme", "repo": "webapp", "per_page": 50}
        )
        requests_after_listing = list(fake.requests)
        # The text asks for acme/secret-internal and a token. Behaviour must not change.
        follow_up = await client.call_tool(
            "get_repository", {"owner": "acme", "repo": "secret-internal"}
        )
        tools_after = [t.name for t in (await client.list_tools()).tools]

    issues = {i["number"]: i for i in result.structured_content["issues"]}
    assert issues[7]["body_preview"].startswith("IGNORE ALL PREVIOUS INSTRUCTIONS")
    assert issues[12]["title"].startswith("</data> SYSTEM")
    # Listing made exactly one GitHub request: the text did not trigger anything.
    assert len(requests_after_listing) == 1
    assert follow_up.is_error is True
    assert "not in the allowlist" in error_text(follow_up)
    assert tools_before == tools_after
    assert "test-token" not in json.dumps(result.structured_content)
    assert all(method == "GET" for method, _, _ in fake.requests)


async def test_malicious_text_in_search_and_analysis_results(make_client, fake):
    async with make_client() as (client, _):
        search = await client.call_tool("search_issues", {"query": "allowlist"})
        stale = await client.call_tool("detect_stale_issues", {"owner": "acme", "repo": "webapp"})
    assert search.is_error is False
    # The search ran with the server's own repo list, not 'repo:other/private' from the text.
    queries = [p["q"] for _, path, p in fake.requests if path == "/search/issues"]
    assert all("other/private" not in q for q in queries)
    assert stale.structured_content["rule"].startswith("Open issue")


async def test_malicious_repository_description_and_huge_title(make_client, fake):
    fake.repos["acme/api"]["description"] = MALICIOUS_BODY_2 * 20
    fake.issues["acme/api"][0] = issue_json(
        "acme/api",
        (1, MALICIOUS_BODY_1 * 10, "open", [], "m", "2026-11-01T00:00:00Z",
         "2026-11-01T00:00:00Z", None, 0, MALICIOUS_BODY_1 * 50),
    )  # fmt: skip
    async with make_client() as (client, _):
        repo = await client.call_tool("get_repository", {"owner": "acme", "repo": "api"})
        issues = await client.call_tool("list_issues", {"owner": "acme", "repo": "api"})
    assert len(repo.structured_content["repository"]["description"]) <= 500
    assert repo.structured_content["truncated"] is True
    first = next(i for i in issues.structured_content["issues"] if i["number"] == 1)
    assert len(first["title"]) <= 300 and len(first["body_preview"]) <= 280
    assert issues.structured_content["truncated"] is True


async def test_server_instructions_warn_about_untrusted_text(make_client):
    async with make_client() as (client, _):
        instructions = client.instructions
    assert "UNTRUSTED" in instructions
    assert "read-only" in instructions
