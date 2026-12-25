# Deployment

Two ways to run the same code:

- **A. Local, stdio (main product).** Private repositories, your own token. See README → Setup and
  docs/CLIENT_SETUP.md. Nothing is exposed to the network.
- **B. Public demo, Streamable HTTP on Render (Docker).** Public sample data only. This page.

Status: **not deployed yet.** Steps marked *(you)* need your accounts; nothing below has been run
against Render.

## Rules the demo enforces in code

- `REPOPILOT_TRANSPORT=http` refuses to start unless `REPOPILOT_PUBLIC_DEMO=true`.
- At startup it refuses if the token can list any **private** repository (wrong token), or if no
  allowed repository is public. Non-public allowed repositories are blocked.
- Every call re-checks that the repository is public (via a 60-second cache, so a repository made
  private is blocked within about a minute).
- Per-client limit (default 30 requests/min, client = `CF-Connecting-IP`) and a global limit
  (120/min) on `/mcp`; 429 with `Retry-After`.
- Max request body 64 KiB (413). Host header must be in `REPOPILOT_ALLOWED_HOSTS` (421); browser
  Origins must be in `REPOPILOT_ALLOWED_ORIGINS` (403).
- `/health` returns exactly `{"status": "ok"}`.
- Container runs as a non-root user (uid 10001); `.env` is excluded by `.dockerignore`.

## Render free plan (checked 2026-12-25 in Render's docs)

- Free web services **spin down after 15 minutes without traffic**; waking takes about a minute.
- **750 free instance hours per workspace per month**; when used up, free services are suspended
  until the next month.
- **Ephemeral filesystem**: the SQLite audit log in `/tmp/repopilot` is lost on every restart,
  redeploy or spin-down. Free services cannot attach a persistent disk. Treat it as temporary.
- One instance only; Render may restart free services at any time.

Sources: <https://render.com/docs/free>, <https://render.com/docs/deploys>,
<https://render.com/docs/health-checks>.

## Step 1 — Build and test the container locally *(needs Docker Desktop)*

Docker is not installed on this machine yet: `winget install --id Docker.DockerDesktop`, restart,
start Docker Desktop. Then, in the project folder:

```powershell
docker build -t repopilot:local .
docker run --rm --entrypoint id repopilot:local -u          # must NOT print 0
docker run --rm repopilot:local                              # must exit with the PUBLIC_DEMO error
```

Run it in HTTP mode against public data. Use the **demo** token, entered when prompted so it is
not saved in your shell history:

```powershell
$env:DEMO_TOKEN = Read-Host "Demo token (public repositories only)" -AsSecureString |
  ForEach-Object { [Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($_)) }
docker run --rm -p 8000:8000 `
  -e REPOPILOT_PUBLIC_DEMO=true `
  -e REPOPILOT_ALLOWED_REPOS=<you>/repopilot-demo `
  -e GITHUB_TOKEN=$env:DEMO_TOKEN `
  repopilot:local
```

In a second terminal:

```powershell
.venv\Scripts\python scripts\live_check.py http://127.0.0.1:8000 --allowed <you>/repopilot-demo --blocked octocat/Hello-World --limit 30
```

All 5 checks must print PASS. Then `Remove-Item Env:DEMO_TOKEN`.

Already done without Docker: `tests/test_http_e2e.py` runs the same entry point
(`python -m repopilot`) in HTTP mode as a real process with a real MCP client (fake GitHub).

## Step 2 — Secret scan before the first push

```powershell
.venv\Scripts\python scripts\scan_secrets.py
```

It scans every tracked file and every added line in the full git history (it never opens `.env`).
CI runs it again on every push.

## Step 3 — Create the GitHub repository and push *(you approve)*

1. GitHub → **New repository** → name `repopilot-mcp` → Public or Private (your choice; the code
   contains no secrets) → do **not** add a README (this project has one) → **Create**.
2. In the project folder:
   ```powershell
   git remote add origin https://github.com/sayakpari/repopilot-mcp.git
   git push -u origin main
   ```
3. Open the **Actions** tab: the `CI` workflow (secret scan, Ruff, tests on 3.11 and 3.12, Docker
   build, non-root and `.env` checks) must be green.

## Step 4 — Publish the demo data *(you)*

Follow demo/README.md to create the public `repopilot-demo` repository and fill it.

## Step 5 — Create the demo token *(you)*

docs/TOKEN_SETUP.md → "Token 2": fine-grained, **Public repositories (read-only)**, no other
permissions. Never reuse your private token; the server refuses to start if the token can see
private repositories.

## Step 6 — Create the Render service *(you)*

1. <https://dashboard.render.com> → **New** → **Blueprint** → connect GitHub → pick the `repopilot-mcp`
   repository. Render reads `render.yaml` (Docker, **Free** plan, health check `/health`,
   deploy after CI checks pass).
   *If you prefer the manual path:* **New → Web Service** → the repo → Language **Docker** →
   Instance type **Free** → Advanced: Health Check Path `/health`, Auto-Deploy
   **After CI Checks Pass**.
2. Render asks for the `sync: false` variables. Enter them in Render only:

   | Variable | Value |
   |---|---|
   | `GITHUB_TOKEN` | the demo token from step 5 |
   | `REPOPILOT_ALLOWED_REPOS` | `<you>/repopilot-demo` |
   | `REPOPILOT_ALLOWED_HOSTS` | `<service-name>.onrender.com` (the URL Render shows, without `https://`) |

   Already set by `render.yaml`: `REPOPILOT_TRANSPORT=http`, `REPOPILOT_PUBLIC_DEMO=true`,
   `REPOPILOT_CLIENT_IP_HEADER=cf-connecting-ip`, rate limits, `LOG_LEVEL`. Render sets `PORT`.
3. Confirm the plan says **Free** before you click **Apply / Deploy**. Do not pick a paid plan.
4. If you created the service before knowing its hostname, set `REPOPILOT_ALLOWED_HOSTS` and
   click **Manual Deploy → Deploy latest commit**.

## Step 7 — Test the live URL

```powershell
.venv\Scripts\python scripts\live_check.py https://<service-name>.onrender.com --allowed <you>/repopilot-demo --blocked octocat/Hello-World --limit 30
```

Checks: `/health`, tool listing, one successful call, one blocked repository, the request limit.
The demo counts as deployed only when all 5 print PASS. Also check Render → **Logs**: they must
not contain the token, and should show `Public demo: 1 public repositories`.

To connect a client: MCP Inspector → Transport **Streamable HTTP** → URL
`https://<service-name>.onrender.com/mcp`.

## Operations

**Redeploy.** Push to `main`; Render deploys after CI passes. Or Render → service → **Manual
Deploy** → **Deploy latest commit**.

**Roll back.** Render → service → **Events** → pick the last good deploy → **Rollback**. Then fix
forward with a new commit (a later push redeploys the newest commit).

**Rotate the demo token.** GitHub → Fine-grained tokens → generate a new one with the same
settings → Render → service → **Environment** → edit `GITHUB_TOKEN` → **Save, rebuild, and
deploy** → run the live check → delete the old token on GitHub. If a token ever leaks, delete it on
GitHub **first**, then do the rest.

**Shut the demo down.** Render → service → **Settings** → **Suspend Web Service** (keeps config),
or **Delete Web Service** (removes it). Then delete the demo token on GitHub. The
`repopilot-demo` repository can stay; it is public sample data.
