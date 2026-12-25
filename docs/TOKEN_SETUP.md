# Token setup

repopilot-mcp only reads. Use a **fine-grained personal access token** with the smallest access that works.
Never paste a token into a chat, an issue, a commit or a screenshot.

## Token 1 — your private, local token (stdio mode)

1. Open GitHub → your avatar → **Settings** → **Developer settings** → **Personal access tokens** →
   **Fine-grained tokens** → **Generate new token**.
2. Name: `repopilot-local`. Expiration: 30 or 90 days.
3. Resource owner: your account (or the organisation that owns the repositories).
4. Repository access: **Only select repositories** → pick exactly the repositories you will put in
   `REPOPILOT_ALLOWED_REPOS`.
5. Repository permissions (everything else stays **No access**):
   - **Metadata: Read-only** (always required; GitHub adds it automatically)
   - **Issues: Read-only**
   - **Pull requests: Read-only**
6. Click **Generate token** and copy it once.
7. In the project folder, in PowerShell:

   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```

   Put the token after `GITHUB_TOKEN=` and your repositories after `REPOPILOT_ALLOWED_REPOS=`.
   Save and close. `.env` is in `.gitignore` and `.dockerignore`.

## Token 2 — the public demo token (Render, http mode)

A **separate** token, so the hosted demo can never see private code even if misconfigured.

1. Generate a new fine-grained token named `repopilot-demo`.
2. Repository access: **Public repositories (read-only)**.
3. No other permissions.
4. Paste it only into Render's **Environment** settings as `GITHUB_TOKEN` (see docs/DEPLOYMENT.md).
   Never put it in `.env` on your machine, in the repository or in the Docker image.

## Permissions per tool

| Tool | Endpoint(s) | Fine-grained permission |
|---|---|---|
| list_repositories | `GET /repos/{o}/{r}` for each allowed repo | Metadata: read |
| get_repository | `GET /repos/{o}/{r}` | Metadata: read |
| list_issues | `GET /repos/{o}/{r}/issues` | Issues: read |
| search_issues | `GET /search/issues` | Issues: read (+ Metadata) |
| list_pull_requests | `GET /repos/{o}/{r}/pulls` | Pull requests: read |
| detect_stale_issues | `GET /repos/{o}/{r}/issues` | Issues: read |
| analyze_review_bottlenecks | `GET /repos/{o}/{r}/pulls`, `GET /repos/{o}/{r}/pulls/{n}/reviews` | Pull requests: read |
| get_repository_health | `GET /repos/{o}/{r}`, `GET /search/issues` | Metadata, Issues, Pull requests: read |

Search covers pull requests too (`is:pr`), which is why health needs Pull requests: read for private
repositories. For public repositories every endpoint works with the "Public repositories" token.

## Rotating a token

1. Generate the new token (same settings).
2. Replace the value in `.env` (local) or in Render → Environment (demo), then restart.
3. Delete the old token on GitHub's Fine-grained tokens page.
