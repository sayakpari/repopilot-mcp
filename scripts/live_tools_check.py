"""Live read-only check of all 8 tools against the real GitHub API.

    .venv\\Scripts\\python scripts\\live_tools_check.py [--repo owner/name]

Settings come from .env (read by RepoPilot's own loader inside this process) and the
environment. Output shows only repository names, counts, timings and error messages: never the
token, headers or issue bodies. Only GET requests are made (the client has no other method).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from typing import Any

from mcp.client import Client

from repopilot.config import load_settings
from repopilot.server import build_server, setup_logging


def summarise(tool: str, data: dict[str, Any]) -> str:
    if tool == "list_repositories":
        names = [r["full_name"] for r in data["repositories"]]
        failed = [f["repository"] for f in data["failed_repositories"]]
        return f"{len(names)} of {data['total_allowed']} allowed repos; failed={failed}"
    if tool == "get_repository":
        r = data["repository"]
        return (
            f"{r['full_name']} visibility={r['visibility']} stars={r['stars']} "
            f"open_issues+prs={r['open_issues_and_pull_requests']} pushed={r['pushed_at']}"
        )
    if tool == "list_issues":
        return f"{len(data['issues'])} issues on page 1, has_more={data['has_more']}"
    if tool == "search_issues":
        return (f"total_count={data['total_count']} returned={len(data['issues'])} "
                f"searched={len(data['searched_repositories'])} repos "
                f"failed={[f['repository'] for f in data['failed_repositories']]}")  # fmt: skip
    if tool == "list_pull_requests":
        return f"{len(data['pull_requests'])} PRs on page 1, has_more={data['has_more']}"
    if tool == "detect_stale_issues":
        stale = len(data["stale_issues"])
        return f"scanned={data['scanned_items']} stale={stale} cutoff={data['cutoff']}"
    if tool == "analyze_review_bottlenecks":
        return (f"checked={data['checked_pull_requests']} drafts={data['skipped_drafts']} "
                f"younger={data['younger_than_limit']} "
                f"no_reviewer={len(data['no_reviewer_assigned'])} "
                f"pending={len(data['review_requested_pending'])} "
                f"reviewed={len(data['reviewed_no_pending_request'])}")  # fmt: skip
    if tool == "get_repository_health":
        return ", ".join(f"{m['name']}={m['value']}" for m in data["metrics"])
    return ""


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", help="allowed owner/name to use (default: the first one)")
    args = parser.parse_args()

    settings = load_settings()
    setup_logging("WARNING")
    if not settings.allowed_repos:
        print("REPOPILOT_ALLOWED_REPOS is empty.")
        return 1
    target = (args.repo or settings.allowed_repos[0]).lower()
    owner, repo = target.split("/")
    print(f"Token present: {settings.github_token is not None}")
    print(
        f"Allowed repositories ({len(settings.allowed_repos)}): {', '.join(settings.allowed_repos)}"
    )
    print(f"Per-repository checks use: {target}\n")

    server, rt = build_server(settings)
    one = {"owner": owner, "repo": repo}
    calls = [
        ("list_repositories", {}),
        ("get_repository", one),
        ("list_issues", {**one, "state": "all", "per_page": 10}),
        ("search_issues", {"query": "error", "per_page": 10}),
        ("list_pull_requests", {**one, "state": "all", "per_page": 10}),
        ("detect_stale_issues", one),
        ("analyze_review_bottlenecks", one),
        ("get_repository_health", one),
    ]
    blocked = [
        ("get_repository", {"owner": "octocat", "repo": "Hello-World"}, "outside allowlist"),
        ("search_issues", {"query": "repo:octocat/Hello-World bug"}, "repo: qualifier"),
    ]
    failures = 0
    try:
        async with Client(server) as client:
            for tool, arguments in calls:
                start = time.perf_counter()
                result = await client.call_tool(tool, arguments)
                ms = (time.perf_counter() - start) * 1000
                if result.is_error:
                    failures += 1
                    text = " ".join(getattr(b, "text", "") for b in result.content)[:300]
                    print(f"FAIL  {tool:28} {ms:7.0f} ms  {text}")
                    continue
                data = result.structured_content or {}
                warn = data.get("warnings") or []
                print(f"PASS  {tool:28} {ms:7.0f} ms  {summarise(tool, data)}")
                for w in warn:
                    print(f"        warning: {w[:200]}")
            print()
            for tool, arguments, why in blocked:
                result = await client.call_tool(tool, arguments)
                ok = bool(result.is_error)
                failures += 0 if ok else 1
                text = " ".join(getattr(b, "text", "") for b in result.content)[:160]
                print(f"{'PASS' if ok else 'FAIL'}  blocked: {tool} ({why}) -> {text}")
    finally:
        await rt.github.aclose()
    print(f"\n{len(calls) + len(blocked) - failures}/{len(calls) + len(blocked)} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
