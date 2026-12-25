"""Serve the test suite's fake GitHub API on a fixed port (CI container smoke test only).

python scripts/ci_fake_github.py 9000
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from fake_github import FakeGitHubServer

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    with FakeGitHubServer(port=port) as server:
        print(f"fake GitHub at {server.url}", flush=True)
        while True:
            time.sleep(3600)
