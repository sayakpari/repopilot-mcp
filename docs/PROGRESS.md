# Progress

Read this first in a new session. Spec: docs/SPEC.md. Learning notes: docs/LEARN.md.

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
  fields RepoPilot uses; it avoids `assignee` and `merge_commit_sha`).
- GitHub Actions: `actions/checkout@v7`, `actions/setup-python@v7` (current majors).
- Extra env vars beyond the spec, for the HTTP demo: `REPOPILOT_HOST`, `REPOPILOT_ALLOWED_HOSTS`,
  `REPOPILOT_ALLOWED_ORIGINS`, `REPOPILOT_RATE_LIMIT_PER_MINUTE`.
- Added `src/repopilot/runtime.py` (not in the spec's file list) to hold shared state and the
  error/audit wrapper without a circular import between server.py and tools/.
- `REPOPILOT_GITHUB_API_URL` overrides the API base URL (tests use a local fake GitHub);
  `REPOPILOT_ENV_FILE` points at a .env file (so Claude Desktop config never holds the token).
- MCP Inspector docs require Node.js 22.23.4+/24.22.1+/26.12.1+; this machine has 24.16.0.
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
| 8 Deployment | code + docs done (191 tests); NOT DEPLOYED: waiting on push approval and Render setup |

## Post-Stage-8 checklist (user request of 2026-12-25)

| Step | Status |
|---|---|
| 1 Live check of all 8 tools | BLOCKED: no `RepoPilot\.env` file exists (checked by file name only; contents never read). `scripts/live_tools_check.py` is ready. Made the `.env` loader accept a UTF-8 BOM and UTF-16 (2 new tests). |
| 2 Docker in GitHub Actions | CI job builds the image, checks non-root / no `.env` / refuses without demo flag, then runs the container in HTTP mode against a fake GitHub and runs `scripts/live_check.py` (5 checks) plus the Docker HEALTHCHECK and a log check for the token. Rehearsed locally without Docker (same entry point and settings): 5/5 PASS. **Not yet run on GitHub.** **Local Docker test: NOT DONE (user chose not to install Docker).** |
| 3 Secret scan + push list | see below |
| 4 Repos + deployment walkthrough | not started |
| 5 Eval model suggestion | not started; no paid calls made |

## Waiting on the user

- Create `RepoPilot\.env` with GITHUB_TOKEN and REPOPILOT_ALLOWED_REPOS (docs/TOKEN_SETUP.md),
  then step 1 can run.
- Approve the push (step 3), the eval model and cost (step 5).
