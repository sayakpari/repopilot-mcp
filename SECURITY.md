# Security

## Reporting a problem

Please do not open a public issue for a security problem. Use GitHub's **Report a vulnerability**
(private vulnerability reporting) on this repository.

## What repopilot-mcp protects against

| Risk | Protection | Tested in |
|---|---|---|
| Reading repositories you did not intend to expose | Allowlist from config, checked in code before every GitHub request; empty allowlist blocks everything; names validated by regex; renamed-repo redirects re-checked | `test_security.py`, `test_get_repository.py` |
| Search escaping the allowlist | `repo:`, `org:`, `user:` rejected in the query; server appends `repo:` for each allowed repository; every result's `repository_url` re-checked | `test_core_tools.py`, `test_security.py` |
| Changing data | No write tools; the GitHub client has only `get()`; a static test fails if any `.post(`/`.put(`/`.delete(`-style call appears in the source; tools annotated `readOnlyHint` | `test_security.py`, `test_github_client.py` |
| Token leaks | `SecretStr` in config; token never logged; redaction filter on every log handler (also tracebacks); audit log stores redacted arguments only; `.env` excluded from git and the Docker image | `test_security.py`, `test_config.py` |
| Prompt injection in GitHub text | Server never interprets GitHub text; text marked UNTRUSTED in tool schemas and server instructions; control, zero-width and RTL-override characters stripped; bodies cut to 280-character previews | `test_security.py`; model behaviour in `evals/` |
| stdio protocol corruption | All logs go to stderr | `test_stdio_e2e.py`, `test_security.py` |
| Public HTTP demo misuse | Refuses to start unless `REPOPILOT_PUBLIC_DEMO=true`; only public repositories (checked at startup and per call); per-client rate limit; max request size; Host/Origin checks; `/health` reveals no configuration; container runs as non-root | `test_http.py` |

## Token permissions

Use a fine-grained personal access token, read-only, limited to the repositories on the allowlist.

| Tool | GitHub endpoints | Permission (read-only) |
|---|---|---|
| list_repositories, get_repository | `GET /repos/{o}/{r}` | Metadata |
| list_issues, detect_stale_issues | `GET /repos/{o}/{r}/issues` | Issues |
| search_issues | `GET /search/issues` | Issues |
| list_pull_requests | `GET /repos/{o}/{r}/pulls` | Pull requests |
| analyze_review_bottlenecks | `GET /repos/{o}/{r}/pulls`, `GET /repos/{o}/{r}/pulls/{n}/reviews` | Pull requests |
| get_repository_health | `GET /repos/{o}/{r}`, `GET /search/issues` (issues and PRs) | Metadata, Issues, Pull requests |

The hosted demo uses a **separate** token with "Public repositories (read-only)" access only.
Step-by-step: [docs/TOKEN_SETUP.md](docs/TOKEN_SETUP.md).

## What is stored

- `audit` table in SQLite (`DATABASE_PATH`): time, tool, redacted arguments (strings cut to 200
  characters), outcome, error type, duration, and in HTTP mode a 12-character hash of the client
  address. No results, no issue bodies, no tokens, no headers.
- On the hosted demo the database is temporary (Render free instances have an ephemeral filesystem).

## Known limits

- Redaction matches known token formats and sensitive key names; a secret in an unknown format
  inside free text could still be logged as an argument (strings are cut to 200 characters).
- The allowlist cannot stop a model from *misreporting* what it read. Answers should be checked
  against the linked GitHub pages for anything important.
- Rate limiting in the demo is per server instance, in memory; it resets on restart.
