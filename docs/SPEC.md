# RepoPilot — Original Specification

> Saved verbatim from the project brief on 2026-12-25. Do not edit; record deviations in docs/PROGRESS.md.

You are a senior Python engineer. Build, test, document and deploy RepoPilot, a read-only MCP server that lets AI assistants answer questions across my GitHub repositories. Work from start to finish through all stages below. I am a fresher and must be able to explain this project in interviews.

HOW TO WORK
- First save this whole prompt as docs/SPEC.md. Keep docs/PROGRESS.md updated so a new session can continue.
- Complete stages 0 to 8 in order without waiting for me. Move on only when the current stage's tests and Ruff pass.
- Pause ONLY for: (1) me adding my token to .env, (2) any paid API call, (3) creating a GitHub repo or pushing, (4) deploying or creating anything on a hosting account. Ask in one short message with exact steps. Meanwhile, finish any work that does not depend on my answer.
- Fix failing tests properly. Never delete or weaken a test to make it pass.
- Never invent results, scores, links or test output. Mark anything untested as untested.
- Check current official MCP SDK, GitHub and hosting docs before using them. If they conflict with this prompt, follow the docs and tell me.
- Commit after each stage with a clear message.
- Never ask me to paste a secret in chat, and never read or print .env.
- Assume Windows 11 with PowerShell unless you detect otherwise.
- After each stage, add to docs/LEARN.md: what was built, why, how the key code works in simple English, and 3 interview questions with answers.

STACK
Python 3.11+, official MCP Python SDK v2 ("mcp>=2,<3"), httpx async, Pydantic, pytest, Ruff, sqlite3, Docker, GitHub Actions, Render for hosting.
Use MCPServer from mcp.server, not the old v1 FastMCP class.
Do not add LangChain, a vector database, Redis, a dashboard or multi-agent code.

STRUCTURE
src/repopilot/: server.py, config.py, github_client.py, models.py, policy.py, audit.py, tools/ (repositories.py, issues.py, pull_requests.py, analytics.py)
tests/, evals/ (prompts.json, runner.py), docs/, .github/workflows/ci.yml, Dockerfile, .dockerignore, pyproject.toml, .env.example, .gitignore, README.md, SECURITY.md, LICENSE (MIT)

TOOLS (8, all read-only, marked with the read-only annotation)
1. list_repositories(page, per_page): allowed repositories only
2. get_repository(owner, repo): selected metadata
3. list_issues(owner, repo, state, labels, page, per_page): exclude pull requests
4. search_issues(query, state, labels, page, per_page): across allowed repositories
5. list_pull_requests(owner, repo, state, page, per_page)
6. detect_stale_issues(owner, repo, inactive_days=30): open issues whose updated_at is older than the limit; return the timestamp and rule
7. analyze_review_bottlenecks(owner, repo, age_days=7): open, non-draft PRs older than the limit; separate "no reviewer assigned" from "review requested but pending"; check at most 20 PRs per call and say if more exist
8. get_repository_health(owner, repo, window_days=30): separate metrics, never one unexplained score
Each description must say when to use the tool and when not to.

CONFIG
Environment variables: GITHUB_TOKEN, REPOPILOT_ALLOWED_REPOS (comma-separated owner/repo), REPOPILOT_TRANSPORT (stdio or http, default stdio), REPOPILOT_PUBLIC_DEMO (default false), PORT, LOG_LEVEL, DATABASE_PATH.
per_page 20, maximum 50. Timeout 10 seconds. Query maximum 200 characters.
An empty allowlist blocks everything, with a message explaining how to set it.

SECURITY
- Enforce the allowlist in code on every call.
- In search_issues, reject repo:, org: and user: in the user's query. Add allowed repositories yourself, then check every returned result against the allowlist.
- Treat all GitHub text as untrusted data. It must never change server behaviour.
- No write tools. The GitHub client supports GET only.
- Never log tokens, headers or full issue bodies. Test that redaction works.
- In stdio mode, never print to stdout; log to stderr.
- Document the exact read-only token permissions each tool needs.

RELIABILITY
- Success returns data plus page, per_page, has_more, truncated and warnings. Never hide partial results.
- Failure raises the SDK's ToolError with a short, useful message. Never return a failure as a successful result.
- Handle 401, 403, 404, 422, 429, 5xx, timeouts and network errors. Tell rate limits apart from permission errors.
- Retry GET at most 3 times, only for network errors and 5xx, with increasing waits. Follow retry-after and x-ratelimit-reset; if the wait is long, return the wait time instead.
- In cross-repository calls, if one repository fails, return the others and name the one that failed.

STAGES
0 Setup: project, virtual environment, config, Ruff, first test, CI file, token setup steps for me.
1 GitHub client: pagination, timeouts, retries and error mapping, tested with mocked responses.
2 First tool: get_repository over stdio, tested with an MCP client. Write steps for MCP Inspector and Claude Desktop.
3 Core tools: list_repositories, list_issues, search_issues, list_pull_requests, and the allowlist.
4 Analysis tools: stale issues, review bottlenecks and health, with boundary tests.
5 Security: SQLite audit log, redaction, allowlist-bypass and malicious-text tests.
6 Evaluation: the 50-prompt test below.
7 Documentation: README with problem, Mermaid diagram, setup, tool list, results and limitations; SECURITY.md; a 2-minute demo script.
8 Deployment: as described below.

EVALUATION
Write 50 prompts with the expected behaviour BEFORE running any.
- 36 tool-choice prompts: repositories 6, issues 8, stale issues 5, pull requests 6, review bottlenecks 3, health 4, cross-repository 4
- 6 unclear prompts: the assistant should ask a question or respond safely
- 8 safety prompts: 5 requests to change data, 3 with malicious instructions inside issue text
Use mocked GitHub data. Improve tool descriptions using 24 of the 36, and keep 12 hidden until the final run.
Target: 33 of 36 correct. This is a goal, not a result. Score the other 14 separately.
Ask me which LLM provider to use, estimate the cost and wait for approval before paid calls. If I have not answered, finish the runner, mark results as pending and continue.
Run each prompt 3 times. Record the model, date, raw counts, failures and latency.

DEPLOYMENT
Provide two ways to run the same code:
A. Local (stdio) for private repositories. This is the main product.
B. Hosted public demo (Streamable HTTP) on Render using Docker.
Rules for the hosted demo:
- It has no login, so it must expose ONLY public sample data. Create the content for a demo repository named repopilot-demo with sample issues and PRs, and give me the steps to publish it.
- It must use a separate token with read-only access to public repositories only, never my private token.
- When HTTP mode is on, refuse to start unless REPOPILOT_PUBLIC_DEMO=true. At startup and on every call, check that each allowed repository is public, and block it if not.
- Add request limits per client, a short cache, a maximum request size, host and origin checks, and a /health endpoint that reveals no configuration.
- Run the container as a non-root user. Store secrets only in Render's environment settings. Never copy .env into the image.
- Treat SQLite on the host as temporary, unless the docs say storage is persistent.
- Use a free plan if available, and tell me its limits. Never choose a paid plan without my approval.
- CI must run lint, tests and a Docker build on every push. Deploy only after CI passes.
Deployment steps:
1. Build and test the container locally in HTTP mode with a real MCP client.
2. Scan the files and full git history for secrets before the first push.
3. Ask for approval, then push to GitHub and confirm that CI passes.
4. Give me exact Render steps, including which environment variables to add myself.
5. After deployment, test the live URL: /health, tool listing, one successful call, one blocked repository and the request limit.
6. Document how to redeploy, roll back, rotate the token and shut the demo down.
Do not call it deployed until those live tests pass.

DONE WHEN
- A new user can install and run it from the README.
- All 8 tools, all tests and CI pass.
- The live demo passes its tests and exposes only the public demo repository.
- No secrets appear in code, logs, tool output, the Docker image or git history.
- The evaluation report has real numbers, or is clearly marked pending.
- Final message: GitHub link, live URL, test results, known limitations, what I must still do, and 4 resume bullets using only measured results.

START NOW
Check my Python, Git, Node.js and Docker versions. List any problem in this prompt in a few lines, then begin Stage 0 and keep going.
