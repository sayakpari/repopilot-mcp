# Progress

Read this first in a new session. Spec: docs/SPEC.md.

## Environment (checked 2026-12-25)

- Windows 11, PowerShell. Python 3.15.3 is the default, but the venv uses **Python 3.12.11** (via uv)
  to match the Docker image and avoid missing wheels.
- Git 2.54.0, Node.js v24.16.0 (for MCP Inspector via npx).
- **Docker is not installed.** CI builds the image; local container testing (Stage 8 step 1) waits
  until Docker Desktop is installed.
- Windows Application Control blocks `.venv\Scripts\pytest.exe`; always run `python -m pytest`
  and `python -m ruff`.

## Commands

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv -e ".[dev]"
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m ruff format --check .
.venv\Scripts\python -m pytest -q
```

## Decisions and deviations from the spec

- MCP SDK: installed mcp 2.4.1; pinned `mcp>=2.4,<3` (spec says `>=2,<3`) because the code is
  verified against 2.4 APIs.
- GitHub REST API version header: `2026-03-10` (newest; its breaking changes do not affect the
  fields repopilot-mcp uses; it avoids `assignee` and `merge_commit_sha`).
- GitHub Actions: `actions/checkout@v7`, `actions/setup-python@v7` (current majors).
- Extra env vars beyond the spec, for the HTTP demo: `REPOPILOT_HOST`, `REPOPILOT_ALLOWED_HOSTS`,
  `REPOPILOT_ALLOWED_ORIGINS`, `REPOPILOT_RATE_LIMIT_PER_MINUTE`.
- Added `src/repopilot/runtime.py` (not in the spec's file list) to hold shared state and the
  error/audit wrapper without a circular import between server.py and tools/.
- `REPOPILOT_GITHUB_API_URL` overrides the API base URL (tests use a local fake GitHub);
  `REPOPILOT_ENV_FILE` points at a .env file (so Claude Desktop config never holds the token).
- MCP Inspector docs require Node.js 22.23.4+/24.22.1+/26.12.1+; this machine has 24.16.0.
- Learning notes are kept privately outside this repository (docs/SPEC.md, the verbatim brief, still
  mentions them).
- Rate limits: never retried blindly. A wait of 5 s or less (Retry-After / x-ratelimit-reset)
  is honoured inside the 3-retry budget; anything longer is returned to the caller as a wait time.

## Stage status

| Stage | Status |
|---|---|
| 0 Setup | done |
| 1 GitHub client | done (44 tests pass) |
| 2 First tool | done (55 tests; stdio subprocess e2e with SDK Client; docs/CLIENT_SETUP.md) |
| 3 Core tools | done (90 tests pass) |
| 4 Analysis tools | done (110 tests pass) |
| 5 Security | done (149 tests pass; found and fixed a traceback token leak) |
| 6 Evaluation | runner + 50 prompts done (164 tests pass); RESULTS PENDING user approval of paid calls |
| 7 Documentation | done (README, SECURITY.md, DEMO_SCRIPT.md) |
| 8 Deployment | code + docs done; pushed and CI passes; NOT DEPLOYED: Render is waiting for token |

## Post-Stage-8 checklist (updated 2026-12-25)

| Step | Status |
|---|---|
| Evaluation cost fix | done: per-model cache prices (checked against the official pricing page); the estimate no longer counts the fixed prompt twice. 192 tests pass. No paid calls made. |
| Use the name repopilot-mcp in all docs | done. Kept on purpose: the Python package/command `repopilot`, `REPOPILOT_*` variables, the `repopilot-demo` sample repository, quoted program output, and docs/SPEC.md (verbatim original brief). |
| README lists what is pending | done: status table at the top and in Results (live check, evaluation, online demo) |
| Final checks (tests, Ruff, secret scan) and push list | done 2026-12-25: 192 tests pass, Ruff clean, no secrets in tracked files or the full git history |
| Push to `sayakpari/repopilot-mcp` | done 2026-12-25: `main` pushed (public repository). Learning notes were removed from the project and the full history first. |
| CI on GitHub, including the Docker test | done: all 3 jobs pass on c8c53a7 (Python 3.11, Python 3.12, Docker build + container smoke test), [run 51809783781](https://github.com/sayakpari/repopilot-mcp/actions/runs/51809783781). Local Docker test not done (user chose not to install Docker). |
| Live check of all 8 tools | **waiting for token** (`scripts/live_tools_check.py` is ready; `.env` is still the unfilled template) |
| Render deployment (online demo) | **waiting for token** |
| Evaluation results | pending: needs the user's approval of paid model calls |

## Waiting on the user

- GitHub token: the user will add it at the end. **Do not ask for it until everything else is done.**
- Later: approve the evaluation model and cost.
