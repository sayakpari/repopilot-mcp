"""Policy: what is allowed. Enforced in code on every tool call.

Nothing returned by GitHub is ever read by this module as a rule. The allowlist comes only from
configuration at startup.
"""

from __future__ import annotations

import re
import unicodedata

from mcp.server.mcpserver.exceptions import ToolError

from repopilot.config import (
    EMPTY_ALLOWLIST_MESSAGE,
    MAX_PER_PAGE,
    MAX_QUERY_LENGTH,
    OWNER_PATTERN,
    REPO_PATTERN,
)
from repopilot.github_client import GitHubClient, GitHubError

# GitHub search returns at most 1000 results for any query.
SEARCH_RESULT_CAP = 1000
MAX_LABELS = 10
MAX_LABEL_LENGTH = 50
BODY_PREVIEW_CHARS = 280
TITLE_MAX_CHARS = 300

# Qualifiers that would widen a search beyond the allowlist. `\b` also catches "-repo:" forms.
_SCOPE_QUALIFIER = re.compile(r"(?i)\b(repo|org|user)\s*:")
_API_REPO_URL = re.compile(r"^https://api\.github\.com/repos/([^/]+)/([^/]+)$")


class PolicyViolation(ToolError):
    """A call was blocked by policy (allowlist, input limits). Recorded as 'blocked' in audit."""


class Policy:
    def __init__(self, allowed_repos: tuple[str, ...] | list[str]):
        self._allowed = tuple(sorted({r.lower() for r in allowed_repos}))

    @property
    def allowed(self) -> tuple[str, ...]:
        return self._allowed

    def is_allowed(self, full_name: str) -> bool:
        return full_name.lower() in self._allowed

    def require_any(self) -> None:
        if not self._allowed:
            raise PolicyViolation(EMPTY_ALLOWLIST_MESSAGE)

    def require_repo(self, owner: str, repo: str) -> str:
        """Validate the name and the allowlist. Returns the canonical 'owner/repo'."""
        self.require_any()
        owner = (owner or "").strip()
        repo = (repo or "").strip()
        if not OWNER_PATTERN.match(owner) or not REPO_PATTERN.match(repo) or repo in {".", ".."}:
            raise PolicyViolation(
                "Invalid repository name. Use owner and repo separately, for example owner='octo' "
                "and repo='hello-world'."
            )
        full_name = f"{owner}/{repo}".lower()
        if full_name not in self._allowed:
            raise PolicyViolation(
                f"Repository '{full_name}' is not in the allowlist, so RepoPilot will not read it. "
                f"Allowed repositories: {', '.join(self._allowed)}."
            )
        return full_name


def validate_pagination(page: int, per_page: int) -> list[str]:
    if page < 1:
        raise PolicyViolation("page must be 1 or more.")
    if per_page < 1 or per_page > MAX_PER_PAGE:
        raise PolicyViolation(f"per_page must be between 1 and {MAX_PER_PAGE}.")
    return []


def validate_search_pagination(page: int, per_page: int) -> None:
    validate_pagination(page, per_page)
    if page * per_page > SEARCH_RESULT_CAP:
        raise PolicyViolation(
            f"GitHub search only returns the first {SEARCH_RESULT_CAP} results; "
            "narrow the query instead of paging further."
        )


def validate_query(query: str) -> str:
    query = (query or "").strip()
    if not query:
        raise PolicyViolation("query must not be empty.")
    if len(query) > MAX_QUERY_LENGTH:
        raise PolicyViolation(f"query must be at most {MAX_QUERY_LENGTH} characters.")
    if _SCOPE_QUALIFIER.search(query):
        raise PolicyViolation(
            "Do not put repo:, org: or user: in the query. RepoPilot adds the allowed "
            "repositories itself; use the owner/repo tools to target one repository."
        )
    if any(ch in query for ch in "\r\n\x00"):
        raise PolicyViolation("query must be a single line of text.")
    return query


def validate_labels(labels: list[str] | None) -> list[str]:
    if not labels:
        return []
    if len(labels) > MAX_LABELS:
        raise PolicyViolation(f"At most {MAX_LABELS} labels.")
    cleaned = []
    for label in labels:
        label = (label or "").strip()
        if not label or len(label) > MAX_LABEL_LENGTH or any(c in label for c in ',"\r\n'):
            raise PolicyViolation(
                f"Each label must be 1-{MAX_LABEL_LENGTH} characters without commas or quotes."
            )
        cleaned.append(label)
    return cleaned


def repo_from_api_url(url: str | None) -> str | None:
    """'https://api.github.com/repos/O/R' -> 'o/r'. Anything else -> None."""
    if not url:
        return None
    match = _API_REPO_URL.match(url)
    if not match:
        return None
    return f"{match.group(1)}/{match.group(2)}".lower()


_INVISIBLE = {"Cc", "Cf", "Co", "Cs"}


def sanitize_untrusted(text: str | None, limit: int) -> tuple[str | None, bool]:
    """Make user-written GitHub text safe to display. Returns (text, was_truncated).

    Removes control and format characters (including zero-width and right-to-left override
    characters that can hide text), collapses whitespace and cuts to `limit` characters. It does
    not try to "detect" prompt injection; the text is simply never treated as instructions.
    """
    if text is None:
        return None, False
    cleaned = "".join(" " if unicodedata.category(ch) in _INVISIBLE else ch for ch in str(text))
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > limit:
        return cleaned[: limit - 1] + "…", True
    return cleaned, False


class PublicRepoGuard:
    """Public-demo guard: a repository is served only while GitHub says it is public.

    Used on every call in demo mode (through Runtime.require_repo) and once at startup. It asks
    GitHub each time; the GitHub client's short cache (60 s in HTTP mode) keeps this cheap, so a
    repository made private is blocked within a minute.
    """

    def __init__(self, github: GitHubClient):
        self._github = github

    async def is_public(self, full_name: str) -> bool:
        resp = await self._github.get(f"/repos/{full_name}")
        data = resp.data if isinstance(resp.data, dict) else {}
        return data.get("private") is False and data.get("visibility", "public") == "public"

    async def check(self, full_name: str) -> None:
        if not await self.is_public(full_name):
            raise PolicyViolation(
                f"'{full_name}' is not a public repository, so the public demo will not serve it."
            )

    async def startup_check(self, repos: tuple[str, ...]) -> tuple[list[str], list[str]]:
        """Return (public, blocked). Errors count as blocked."""
        public, blocked = [], []
        for name in repos:
            try:
                (public if await self.is_public(name) else blocked).append(name)
            except GitHubError:
                blocked.append(name)
        return public, blocked

    async def token_can_see_private(self) -> bool | None:
        """True if the token can list any private repository (wrong token for a demo).

        None if GitHub would not say (for example a token without access to /user/repos).
        """
        if not self._github.has_token:
            return False
        try:
            resp = await self._github.get("/user/repos", {"visibility": "private", "per_page": 1})
        except GitHubError:
            return None
        return isinstance(resp.data, list) and len(resp.data) > 0
