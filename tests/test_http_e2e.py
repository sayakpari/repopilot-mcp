"""End-to-end: run `python -m repopilot` in HTTP demo mode as a real process.

This is the same entry point the Docker image runs (CMD ["repopilot"]), against a local fake
GitHub. It does not replace testing the container itself (that needs Docker).
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

import httpx
from mcp.client import Client

from fake_github import FakeGitHubServer


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _env(fake_url: str, port: int, tmp_path, **extra) -> dict[str, str]:
    keep = {"SYSTEMROOT", "PATH", "TEMP", "TMP", "HOME", "USERPROFILE"}
    env = {k: v for k, v in os.environ.items() if k in keep}
    env.update(
        {
            "REPOPILOT_TRANSPORT": "http",
            "REPOPILOT_PUBLIC_DEMO": "true",
            "REPOPILOT_HOST": "127.0.0.1",
            "PORT": str(port),
            "REPOPILOT_ALLOWED_REPOS": "acme/webapp,acme/secret-internal",
            "REPOPILOT_GITHUB_API_URL": fake_url,
            "GITHUB_TOKEN": "fake-demo-token",
            "DATABASE_PATH": str(tmp_path / "audit.db"),
            "REPOPILOT_RATE_LIMIT_PER_MINUTE": "6",
        }
    )
    env.update(extra)
    return env


def _start(env, tmp_path) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "repopilot"],
        env=env,
        cwd=str(tmp_path),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _wait_healthy(url: str, proc: subprocess.Popen, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"server exited: {proc.stderr.read().decode()[-2000:]}")
        try:
            if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise AssertionError("server did not become healthy")


async def test_http_process_end_to_end(tmp_path):
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    with FakeGitHubServer() as gh:
        proc = _start(_env(gh.url, port, tmp_path), tmp_path)
        try:
            _wait_healthy(url, proc)
            async with Client(f"{url}/mcp") as client:
                tools = (await client.list_tools()).tools
                ok = await client.call_tool("get_repository", {"owner": "acme", "repo": "webapp"})
                blocked = await client.call_tool(
                    "get_repository", {"owner": "acme", "repo": "secret-internal"}
                )
            codes = []
            async with httpx.AsyncClient() as http:
                for _ in range(8):
                    resp = await http.post(
                        f"{url}/mcp",
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                        headers={"Accept": "application/json, text/event-stream"},
                    )
                    codes.append(resp.status_code)
        finally:
            proc.terminate()
            _, stderr = proc.communicate(timeout=15)
    assert len(tools) == 8
    assert ok.is_error is False
    assert blocked.is_error is True
    assert 429 in codes
    log = stderr.decode(errors="replace")
    assert "fake-demo-token" not in log
    assert "Blocked in public demo" in log


def test_http_process_refuses_without_public_demo(tmp_path):
    port = _free_port()
    with FakeGitHubServer() as gh:
        env = _env(gh.url, port, tmp_path, REPOPILOT_PUBLIC_DEMO="false")
        proc = _start(env, tmp_path)
        _, stderr = proc.communicate(timeout=30)
    assert proc.returncode != 0
    assert b"REPOPILOT_PUBLIC_DEMO=true" in stderr


def test_http_process_refuses_private_capable_token(tmp_path):
    port = _free_port()
    with FakeGitHubServer() as gh:
        gh.fake.token_sees_private = True
        proc = _start(_env(gh.url, port, tmp_path), tmp_path)
        _, stderr = proc.communicate(timeout=30)
    assert proc.returncode != 0
    assert b"can read private repositories" in stderr
    assert b"fake-demo-token" not in stderr
