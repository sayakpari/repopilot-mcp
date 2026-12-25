# repopilot-mcp

[![CI](https://github.com/sayakpari/repopilot-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sayakpari/repopilot-mcp/actions/workflows/ci.yml)

A **read-only MCP server** that lets AI assistants (Claude Desktop, MCP Inspector, any MCP client)
answer questions across a fixed list of your GitHub repositories: *"Which issues in acme/api are
stale?"*, *"Which PRs are stuck waiting for review?"*, *"How active is acme/webapp this month?"*

> **Status: three things are still pending.**
>
> | Pending | What it means |
> |---|---|
> | **Live check** | The 8 tools have not been run against the real GitHub API yet, only against mocked GitHub data. Waiting for a token. |
> | **Evaluation** | No AI model has been run on the 50 prompts yet, so there are no accuracy results. |
> | **Online demo** | Not deployed. There is no public URL yet. |

The project is called `repopilot-mcp`; the Python package and command inside it are `repopilot`.

## The problem

Maintainers juggle several repositories. Questions like "what's been forgotten?" or "where is review
slow?" need many clicks across GitHub, and a general chatbot can't see your repositories. Giving an
AI assistant a GitHub token is risky: it might read repositories you didn't mean to share, follow
instructions hidden inside issue text, or change things.

repopilot-mcp gives the assistant **eight read-only tools**, limited to an **allowlist** you set,
with every answer stating its rules, cutoffs and whether it is partial.

## How it works

```mermaid
flowchart LR
    U[User] --> A["AI assistant<br/>(MCP client)"]
    A -- "MCP: list / call tools<br/>(stdio, or HTTP for the demo)" --> S["repopilot-mcp server<br/>MCPServer + 8 tools"]
    S --> P{"Policy<br/>allowlist, input limits,<br/>public-only in demo"}
    P -- blocked --> E["ToolError<br/>(is_error = true)"]
    P -- allowed --> G["GitHub client<br/>GET only, 10 s timeout,<br/>retries, rate limits"]
    G --> GH[(GitHub REST API)]
    S --> L[("SQLite audit log<br/>redacted arguments")]
    S -. stderr only .-> LOG[Redacted logs]
```

1. The assistant calls a tool, e.g. `detect_stale_issues(owner="acme", repo="api")`.
2. **Policy** checks the repository name and the allowlist *before* any GitHub request.
3. The **GitHub client** sends GET requests only, with timeouts, retries and rate-limit handling.
4. The result comes back as structured data with `page`, `per_page`, `has_more`, `truncated` and
   `warnings`; failures come back as an MCP error, never as fake data.
5. Each call is written to a local SQLite audit log (arguments redacted, no results).

## Tools

All tools are marked `readOnlyHint: true`. Each description tells the model when to use it and when not.

| Tool | Answers | Notes |
|---|---|---|
| `list_repositories(page, per_page)` | Which repositories can you see? | Allowlist only; names any repo that failed |
| `get_repository(owner, repo)` | Language, stars, archived, last push… | Selected fields only |
| `list_issues(owner, repo, state, labels, page, per_page)` | Open bugs in a repo | Pull requests removed (with a warning) |
| `search_issues(query, state, labels, page, per_page)` | Issues about "login" anywhere | Rejects `repo:`/`org:`/`user:`; server adds the allowlist and re-checks results |
| `list_pull_requests(owner, repo, state, page, per_page)` | Open / merged PRs, reviewers | |
| `detect_stale_issues(owner, repo, inactive_days=30)` | What's been forgotten? | Rule + exact cutoff + `updated_at` per issue |
| `analyze_review_bottlenecks(owner, repo, age_days=7)` | Which PRs are stuck? | "No reviewer assigned" vs "review requested, pending"; ≤ 20 PRs per call |
| `get_repository_health(owner, repo, window_days=30)` | Is it active / maintained? | 10 separate metrics with definitions; **no combined score** |

Limits: `per_page` default 20, max 50; search query max 200 characters; GitHub timeout 10 s.

## Setup (Windows 11, PowerShell)

Requirements: Python 3.11+ (3.12 recommended), Git. [uv](https://docs.astral.sh/uv/) is optional.

```powershell
git clone https://github.com/sayakpari/repopilot-mcp.git
cd repopilot-mcp
py -3.12 -m venv .venv            # or: uv venv --python 3.12 .venv
.venv\Scripts\python -m pip install -e ".[dev]"
Copy-Item .env.example .env
notepad .env                      # set GITHUB_TOKEN and REPOPILOT_ALLOWED_REPOS
```

Create the token as described in [docs/TOKEN_SETUP.md](docs/TOKEN_SETUP.md): a fine-grained token,
only your chosen repositories, **Metadata, Issues and Pull requests: read-only**.

Check everything works (no token or network needed):

```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ruff check .
```

Connect a client: [docs/CLIENT_SETUP.md](docs/CLIENT_SETUP.md) (MCP Inspector and Claude Desktop).
The server runs over **stdio** by default: the client starts it with
`.venv\Scripts\python -m repopilot`.

On Windows with Smart App Control, `.venv\Scripts\pytest.exe` may be blocked; `python -m pytest`
always works.

### Configuration

| Variable | Default | Meaning |
|---|---|---|
| `GITHUB_TOKEN` | — | Read-only fine-grained token. Without it: public data only, 60 requests/hour |
| `REPOPILOT_ALLOWED_REPOS` | empty | Comma-separated `owner/repo`. **Empty blocks every call** |
| `REPOPILOT_TRANSPORT` | `stdio` | `stdio` (local) or `http` (public demo only) |
| `REPOPILOT_PUBLIC_DEMO` | `false` | Must be `true` for `http`; then only public repositories are served |
| `PORT` | `8000` | HTTP port |
| `LOG_LEVEL` | `INFO` | Logs go to stderr, redacted |
| `DATABASE_PATH` | `~/.repopilot/audit.db` | SQLite audit log |
| `REPOPILOT_ENV_FILE` | `./.env` | Path to a `.env` file (used by Claude Desktop config) |
| `REPOPILOT_ALLOWED_HOSTS`, `REPOPILOT_ALLOWED_ORIGINS`, `REPOPILOT_RATE_LIMIT_PER_MINUTE` | | HTTP demo only |

## Two ways to run the same code

- **A. Local, stdio — the main product.** Private repositories, your own token, nothing exposed to
  the network.
- **B. Hosted public demo — Streamable HTTP on Render (Docker).** No login, so it refuses to start
  unless `REPOPILOT_PUBLIC_DEMO=true`, serves only public repositories (checked at startup and on
  every call), uses a separate public-only token, and adds per-client request limits, a short cache,
  a request-size limit, Host/Origin checks and a `/health` endpoint. See
  [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Results

- **Tests:** 192 automated tests (pytest) and Ruff lint, all passing locally on 2026-12-25 (Windows,
  Python 3.12). GitHub is mocked. The real server is also tested as a subprocess over stdio and
  over HTTP with the SDK's MCP client. [CI on GitHub Actions](https://github.com/sayakpari/repopilot-mcp/actions/workflows/ci.yml) runs
  the same checks on Python 3.11 and 3.12, then builds the Docker image and tests the running
  container against a fake GitHub; all jobs passed on 2026-12-25.
- **Live check: pending.** The tools have not been run against the real GitHub API yet.
- **Online demo: pending.** Not deployed yet (see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).
- **Evaluation: pending.** 50 prompts written before any run (36 tool-choice, 6 unclear, 8 safety).
  There are no results yet: they need paid model calls, which have not been approved yet. Target:
  33 of 36 tool-choice prompts correct (a goal, not a result). See [evals/REPORT.md](evals/REPORT.md).

## Limitations

- Read-only by design: it cannot close, label, comment, merge or create anything.
- Issue bodies are returned only as 280-character previews.
- `detect_stale_issues` scans at most 150 open items per call; `analyze_review_bottlenecks` checks
  the 20 oldest open PRs; health medians use samples of up to 50 items. Each result says when a
  limit was hit.
- GitHub search returns at most 1,000 results and has its own rate limit (30 requests/minute
  authenticated); `get_repository_health` uses 7 searches per call.
- "Stale" uses `updated_at`, which any comment, label or edit (including bots) resets.
- Prompt injection: the server never acts on GitHub text, but a model reading that text can still be
  misled in its *answer*. The text is marked untrusted, and every tool is read-only, so it cannot
  cause changes.
- The online demo (once deployed) runs on Render's free plan: it sleeps after 15 minutes idle (about a minute to
  wake), and its SQLite audit log is lost on restart.

## Project layout

```
src/repopilot/   server.py, config.py, github_client.py, models.py, policy.py, audit.py,
                 runtime.py, http_app.py, tools/ (repositories, issues, pull_requests, analytics)
tests/           pytest suite + fake_github.py (mocked GitHub data)
evals/           prompts.json, runner.py, REPORT.md
docs/            SPEC, PROGRESS, TOKEN_SETUP, CLIENT_SETUP,
                 DEPLOYMENT, DEMO_SCRIPT
demo/            sample data + script for the public repopilot-demo repository
scripts/         scan_secrets.py (CI secret scan), live_check.py (tests a deployed URL),
                 live_tools_check.py (all 8 tools against real GitHub), ci_fake_github.py
```

## License

MIT — see [LICENSE](LICENSE). Security notes: [SECURITY.md](SECURITY.md).
