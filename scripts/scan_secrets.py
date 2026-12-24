"""Scan tracked files and the full git history for secrets. Exit code 1 if anything is found.

    python scripts/scan_secrets.py

It never opens .env (which is git-ignored) and prints only the file, commit and pattern name,
never the matched value.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PATTERNS = {
    "GitHub classic token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36}\b"),
    "GitHub fine-grained token": re.compile(r"\bgithub_pat_[A-Za-z0-9_]{60,}\b"),
    "Anthropic API key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "Private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "Assigned GITHUB_TOKEN": re.compile(r"GITHUB_TOKEN\s*=\s*['\"]?[A-Za-z0-9_]{20,}"),
}


def git(*args: str) -> str:
    out = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return out.stdout


def scan_text(text: str) -> list[str]:
    return [name for name, pattern in PATTERNS.items() if pattern.search(text)]


def main() -> int:
    findings: list[str] = []

    tracked = git("ls-files").splitlines()
    if any(Path(p).name == ".env" for p in tracked):
        findings.append(".env is tracked by git")
    for rel in tracked:
        if Path(rel).name == ".env":
            continue  # never read it
        path = ROOT / rel
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for name in scan_text(text):
            findings.append(f"working tree: {rel}: {name}")

    # Every added line in every commit on every branch.
    history = git("log", "--all", "-p", "--no-color", "--format=commit %h")
    commit = "?"
    for line in history.splitlines():
        if line.startswith("commit "):
            commit = line.split()[1]
        elif line.startswith("+") and not line.startswith("+++"):
            for name in scan_text(line):
                findings.append(f"history: commit {commit}: {name}")
    ever_env = git("log", "--all", "--format=%h", "--", ".env").split()
    if ever_env:
        findings.append(f".env was committed in: {', '.join(ever_env)}")

    commits = len(git("rev-list", "--all").split())
    if findings:
        print("Possible secrets found:")
        for f in sorted(set(findings)):
            print(f"  - {f}")
        return 1
    print(f"No secrets found in {len(tracked)} tracked files and {commits} commits.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
