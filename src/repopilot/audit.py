"""Audit log (SQLite) and redaction.

The audit log answers "who called which tool, with what arguments, and did it work?". It never
stores tool results, issue bodies, tokens or headers. Every string is passed through `redact()`
first, and every log line goes through `RedactingFilter`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Set by the HTTP middleware for each request; None in stdio mode (a single local user).
current_client: ContextVar[str | None] = ContextVar("repopilot_client", default=None)

MAX_STRING = 200
REDACTED = "[REDACTED]"

# (pattern, replacement). Group 1 keeps a harmless prefix such as "Authorization: ".
_TOKEN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"), REDACTED),  # classic PAT, OAuth, app tokens
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), REDACTED),  # fine-grained PAT
    # "Bearer abc123..." / "token abc123...": only if the value contains a digit, so ordinary
    # words ("token expired") are left alone.
    (re.compile(r"(?i)\b((?:bearer|token)\s+)(?=\S*\d)[A-Za-z0-9._~+/=-]{8,}"), r"\1" + REDACTED),
    (re.compile(r"(?i)(authorization\s*[:=]\s*)\S+"), r"\1" + REDACTED),
    (re.compile(r"(?i)(github_token\s*[:=]\s*)\S+"), r"\1" + REDACTED),
]
_SENSITIVE_KEYS = {
    "authorization",
    "token",
    "github_token",
    "password",
    "secret",
    "cookie",
    "set-cookie",
    "headers",
    "body",
    "api_key",
}


def redact_text(text: str) -> str:
    for pattern, replacement in _TOKEN_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _shorten(text: str) -> str:
    if len(text) <= MAX_STRING:
        return text
    return f"{text[:MAX_STRING]}…[+{len(text) - MAX_STRING} chars]"


def redact(value: Any) -> Any:
    """Return a copy that is safe to log: secrets masked, long strings cut, keys checked."""
    if isinstance(value, dict):
        return {
            k: REDACTED if str(k).lower() in _SENSITIVE_KEYS else redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _shorten(redact_text(value))
    return value


class RedactingFilter(logging.Filter):
    """Applied to the log handler, so it covers every logger (ours, the SDK's, uvicorn's)."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        record.msg = _shorten_log(redact_text(message))
        record.args = None
        # Tracebacks are normally formatted *after* filters run, so a secret inside an exception
        # message would slip through. Format it here, redact it, and drop the raw exception.
        if record.exc_info:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
            record.exc_info = None
        if record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        if record.stack_info:
            record.stack_info = redact_text(record.stack_info)
        return True


def _shorten_log(text: str, limit: int = 2000) -> str:
    return text if len(text) <= limit else text[:limit] + "…[log line cut]"


def client_fingerprint(client: str | None) -> str | None:
    """Store a short hash, not the raw IP address."""
    if not client:
        return None
    return hashlib.sha256(client.encode()).hexdigest()[:12]


class AuditLog:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                tool TEXT NOT NULL,
                arguments TEXT NOT NULL,
                outcome TEXT NOT NULL,
                error_type TEXT,
                duration_ms INTEGER NOT NULL,
                client TEXT
            )"""
        )
        self._db.commit()

    def record(
        self,
        *,
        tool: str,
        arguments: dict[str, Any],
        outcome: str,
        error_type: str | None,
        duration_ms: float,
    ) -> None:
        row = (
            datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            tool,
            json.dumps(redact(arguments), ensure_ascii=False, default=str),
            outcome,
            error_type,
            round(duration_ms),
            client_fingerprint(current_client.get()),
        )
        with self._lock:
            self._db.execute(
                "INSERT INTO audit (ts, tool, arguments, outcome, error_type, duration_ms, client)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                row,
            )
            self._db.commit()

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._db.execute(
                "SELECT ts, tool, arguments, outcome, error_type, duration_ms, client "
                "FROM audit ORDER BY id DESC LIMIT ?",
                (limit,),
            )
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    def close(self) -> None:
        with self._lock:
            self._db.close()
