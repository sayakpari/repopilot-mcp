"""Check a deployed RepoPilot demo. Makes only read requests to the demo URL.

    python scripts/live_check.py https://<service>.onrender.com \
        --allowed <you>/repopilot-demo --blocked octocat/Hello-World --limit 30

Checks, in order:
  1. GET /health returns {"status": "ok"} and nothing else
  2. tools/list returns the 8 tools
  3. one successful call (get_repository on --allowed)
  4. a repository outside the allowlist is blocked (--blocked)
  5. the per-client request limit returns 429 (sends --limit + 2 quick requests)
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time

import httpx
from mcp.client import Client

EXPECTED_TOOLS = 8


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--allowed", required=True, help="owner/repo on the demo allowlist")
    parser.add_argument("--blocked", required=True, help="owner/repo NOT on the allowlist")
    parser.add_argument("--limit", type=int, default=30, help="per-client requests per minute")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    results: list[tuple[str, bool, str]] = []

    async with httpx.AsyncClient(timeout=90) as http:  # free instances can take ~1 min to wake
        started = time.monotonic()
        health = await http.get(f"{base}/health")
        ok = health.status_code == 200 and health.json() == {"status": "ok"}
        results.append(("1 /health", ok, f"{health.status_code} {health.text[:80]} "
                        f"({time.monotonic() - started:.1f}s)"))  # fmt: skip

    async with Client(f"{base}/mcp") as client:
        tools = (await client.list_tools()).tools
        results.append(("2 tool listing", len(tools) == EXPECTED_TOOLS, f"{len(tools)} tools"))
        owner, repo = args.allowed.split("/")
        good = await client.call_tool("get_repository", {"owner": owner, "repo": repo})
        detail = (good.structured_content or {}).get("repository", {}).get("full_name", "error")
        results.append(("3 successful call", not good.is_error, detail))
        owner, repo = args.blocked.split("/")
        bad = await client.call_tool("get_repository", {"owner": owner, "repo": repo})
        text = " ".join(getattr(b, "text", "") for b in bad.content)[:100]
        results.append(("4 blocked repository", bool(bad.is_error), text))

    # Wait out the window used by steps 2-4 so step 5 measures the limit cleanly.
    await asyncio.sleep(61)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    headers = {"Accept": "application/json, text/event-stream"}
    codes = []
    async with httpx.AsyncClient(timeout=30) as http:
        for _ in range(args.limit + 2):
            codes.append((await http.post(f"{base}/mcp", json=body, headers=headers)).status_code)
    first_429 = codes.index(429) + 1 if 429 in codes else None
    results.append(("5 request limit", first_429 is not None,
                    f"first 429 at request {first_429} of {len(codes)}"))  # fmt: skip

    for name, passed, detail in results:
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {detail}")
    return 0 if all(p for _, p, _ in results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
