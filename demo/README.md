# repopilot-demo — public sample data for the hosted demo

The hosted demo has no login, so it must only ever read **public sample data**. This folder holds
that data: 7 issues (2 closed, one deliberate prompt-injection sample), 3 pull requests (one draft,
one merged), and a script that creates them.

## Publish it (you do this; nothing here runs automatically)

1. Create the repository on GitHub: **New repository** → name `repopilot-demo` → **Public** →
   tick **Add a README file** → **Create repository**.
2. Install and sign in to the GitHub CLI (once):
   ```powershell
   winget install --id GitHub.cli
   gh auth login
   ```
3. From the repopilot-mcp project folder:
   ```powershell
   powershell -ExecutionPolicy Bypass -File demo\create_demo.ps1 -Owner <your-github-username>
   ```
   The script refuses to run unless `<you>/repopilot-demo` exists and is public.
4. Check on GitHub: 5 open issues + 2 closed, 2 open PRs (one draft) + 1 merged.

## What the demo can and cannot show

- Issues created today are not stale yet. `detect_stale_issues` with the default 30 days returns
  nothing until the data is a month old; use `inactive_days=1` the day after publishing.
- A solo account cannot request reviews from itself, so `analyze_review_bottlenecks` will report
  PRs as "no reviewer assigned" (after `age_days`). Add a collaborator if you want to show
  "review requested but pending".
- GitHub does not allow back-dating issues, so these limits are real, not bugs.
