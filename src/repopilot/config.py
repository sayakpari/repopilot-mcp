"""Configuration: read environment variables once, validate them, and expose fixed limits.

Everything the server is allowed to do is decided here and in policy.py, never by
text that comes back from GitHub.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

# Fixed limits from the specification.
DEFAULT_PER_PAGE = 20
MAX_PER_PAGE = 50
REQUEST_TIMEOUT_SECONDS = 10.0
MAX_QUERY_LENGTH = 200
MAX_RETRIES = 3
# A rate-limit wait longer than this is reported to the caller instead of slept through.
MAX_RATE_LIMIT_WAIT_SECONDS = 5.0
GITHUB_API_URL = "https://api.github.com"
# Checked on 2026-12-25: newest REST API version, see docs.github.com/en/rest/about-the-rest-api.
GITHUB_API_VERSION = "2026-03-10"

OWNER_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")

EMPTY_ALLOWLIST_MESSAGE = (
    "No repositories are allowed, so every call is blocked. Set REPOPILOT_ALLOWED_REPOS to a "
    "comma-separated list such as 'octocat/hello-world,octocat/spoon-knife' in your .env file "
    "or MCP client configuration, then restart the server."
)


class ConfigError(ValueError):
    """Raised when the environment is invalid. The message never contains secret values."""


def is_valid_repo_name(full_name: str) -> bool:
    parts = full_name.split("/")
    if len(parts) != 2:
        return False
    owner, repo = parts
    if repo in {".", ".."}:
        return False
    return bool(OWNER_PATTERN.match(owner)) and bool(REPO_PATTERN.match(repo))


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _parse_bool(name: str, value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    lowered = value.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false, got {value!r}.")


def default_database_path() -> str:
    return str(Path.home() / ".repopilot" / "audit.db")


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    github_token: SecretStr | None = None
    allowed_repos: tuple[str, ...] = ()
    transport: Literal["stdio", "http"] = "stdio"
    public_demo: bool = False
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_path: str = Field(default_factory=default_database_path)
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    rate_limit_per_minute: int = Field(default=30, ge=1, le=10_000)
    # All clients together, so a spoofed client address cannot exhaust the token's GitHub quota.
    global_rate_limit_per_minute: int = Field(default=120, ge=1, le=100_000)
    # Header holding the real client IP behind a trusted proxy (Render: cf-connecting-ip).
    # Empty = use the TCP peer address.
    client_ip_header: str = ""
    # Seconds a GET response is reused. 0 = off. HTTP demo mode uses a short cache.
    cache_ttl_seconds: float = Field(default=0.0, ge=0, le=600)
    max_request_body_bytes: int = Field(default=64 * 1024, ge=1024, le=4 * 1024 * 1024)

    @field_validator("allowed_repos")
    @classmethod
    def _check_repos(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned: list[str] = []
        for item in value:
            if not is_valid_repo_name(item):
                raise ValueError(
                    f"REPOPILOT_ALLOWED_REPOS entry {item!r} is not in owner/repo form."
                )
            lowered = item.lower()
            if lowered not in cleaned:
                cleaned.append(lowered)
        return tuple(cleaned)

    def __repr__(self) -> str:  # SecretStr already masks, this keeps reprs short.
        return f"Settings(transport={self.transport!r}, repos={len(self.allowed_repos)})"


def read_dotenv(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file. Values are returned, never logged."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):  # UTF-16 (PowerShell 5.1 `>` redirect)
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8-sig")  # strips a UTF-8 byte-order mark (Notepad, Out-File)
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
            val = val[1:-1]
        values[key] = val
    return values


def load_settings(
    env: Mapping[str, str] | None = None, dotenv_path: Path | None = None
) -> Settings:
    """Build Settings from the environment. Real environment variables win over .env."""
    merged: dict[str, str] = {}
    if env is None:
        # REPOPILOT_ENV_FILE lets an MCP client (e.g. Claude Desktop) point at the project's .env
        # so the token never has to be written into the client's own config file.
        env_file = os.environ.get("REPOPILOT_ENV_FILE")
        default = Path(env_file) if env_file else Path.cwd() / ".env"
        merged.update(read_dotenv(dotenv_path or default))
        merged.update(os.environ)
    else:
        merged.update(env)

    transport = (merged.get("REPOPILOT_TRANSPORT") or "stdio").strip().lower()
    if transport not in {"stdio", "http"}:
        raise ConfigError("REPOPILOT_TRANSPORT must be 'stdio' or 'http'.")

    port_text = (merged.get("PORT") or "8000").strip()
    if not port_text.isdigit():
        raise ConfigError("PORT must be a number.")

    rate_text = (merged.get("REPOPILOT_RATE_LIMIT_PER_MINUTE") or "30").strip()
    global_text = (merged.get("REPOPILOT_GLOBAL_RATE_LIMIT_PER_MINUTE") or "120").strip()
    if not rate_text.isdigit() or not global_text.isdigit():
        raise ConfigError("Rate limits must be whole numbers.")

    token = (merged.get("GITHUB_TOKEN") or "").strip()
    log_level = (merged.get("LOG_LEVEL") or "INFO").strip().upper()
    default_host = "0.0.0.0" if transport == "http" else "127.0.0.1"  # noqa: S104

    try:
        return Settings(
            github_token=SecretStr(token) if token else None,
            allowed_repos=tuple(_split_csv(merged.get("REPOPILOT_ALLOWED_REPOS"))),
            transport=transport,  # type: ignore[arg-type]
            public_demo=_parse_bool(
                "REPOPILOT_PUBLIC_DEMO", merged.get("REPOPILOT_PUBLIC_DEMO"), False
            ),
            host=(merged.get("REPOPILOT_HOST") or default_host).strip(),
            port=int(port_text),
            log_level=log_level,  # type: ignore[arg-type]
            database_path=(merged.get("DATABASE_PATH") or "").strip() or default_database_path(),
            allowed_hosts=tuple(_split_csv(merged.get("REPOPILOT_ALLOWED_HOSTS"))),
            allowed_origins=tuple(_split_csv(merged.get("REPOPILOT_ALLOWED_ORIGINS"))),
            rate_limit_per_minute=int(rate_text),
            global_rate_limit_per_minute=int(global_text),
            client_ip_header=(merged.get("REPOPILOT_CLIENT_IP_HEADER") or "").strip().lower(),
            cache_ttl_seconds=60.0 if transport == "http" else 0.0,
        )
    except ValueError as exc:
        if isinstance(exc, ConfigError):
            raise
        # Pydantic errors can echo input values; keep only field names and reasons.
        errors = getattr(exc, "errors", None)
        if callable(errors):
            details = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in errors()
            )
            raise ConfigError(f"Invalid configuration: {details}") from None
        raise ConfigError("Invalid configuration.") from None


def check_startup_mode(settings: Settings) -> None:
    """HTTP has no login, so it is only allowed as an explicit public demo."""
    if settings.transport == "http" and not settings.public_demo:
        raise ConfigError(
            "Refusing to start: REPOPILOT_TRANSPORT=http has no login, so it is only allowed "
            "with REPOPILOT_PUBLIC_DEMO=true and public repositories. Use stdio for private "
            "repositories."
        )
